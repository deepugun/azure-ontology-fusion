"""Content-based ontology authoring endpoints for knowledge-base stewards."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException
from jsonschema.exceptions import ValidationError as SchemaError
from pydantic import Field
from rdflib.exceptions import ParserError

from .application_profile import validate_application_profile
from .contracts import ConceptProposal, Contract, ExtractionProfile, identifier
from .discovery import CorpusSource, DiscoveryConfig, discover_ontology_from_corpus
from .fixtures import FixtureModel
from .integrations.http import IntegrationError
from .ontology import OntologyBundle, canonical_ttl, generate_ontology, reconcile_ttl
from .ontology_quality import run_quality
from .rdf_limits import authoring_limits
from .tabular_ontology import MAX_BYTES, scaffold_csv


Turtle = Annotated[str, Field(max_length=5_000_000)]
Namespace = Annotated[str, Field(min_length=1, max_length=1024)]


class MarkdownSource(Contract):
    source_id: str = Field(min_length=1, max_length=128)
    markdown: str = Field(min_length=1, max_length=100_000)


class DiscoverRequest(Contract):
    sources: list[MarkdownSource] = Field(min_length=1, max_length=100)
    namespace: Namespace | None = None
    min_distinct_sources: int = Field(default=1, ge=1, le=100)


class CorpusReport(Contract):
    proposals: list[ConceptProposal] = Field(max_length=50_000)
    extensions: list[ConceptProposal] = Field(max_length=50_000)
    existing_matches: list[str]
    conflicts: list[dict]
    unsupported: list[dict]
    coverage: dict
    proposed_ttl: Turtle
    approved_ttl_sha256: str | None
    review_required: bool
    approved_ontology_mutated: bool


class TableRequest(Contract):
    csv: str = Field(min_length=1, max_length=MAX_BYTES)
    namespace: Namespace
    class_name: str = Field(min_length=1, max_length=128)


class ColumnEvidence(Contract):
    position: int = Field(ge=1, le=128)
    header: str
    iri: str
    datatype: str | None
    observed_counts: dict[str, int]


class ColumnReport(Contract):
    status: str
    source_sha256: str
    ontology_sha256: str
    class_iri: str
    class_label: str
    row_count: int = Field(ge=0, le=10_000)
    columns: list[ColumnEvidence] = Field(min_length=1, max_length=128)
    blank_policy: str


class TableDraft(Contract):
    ontology_ttl: Turtle
    columns: ColumnReport = Field(description="Column-level evidence report from CSV discovery")


class ReconcileRequest(Contract):
    corpus_ttl: Turtle
    fabric_ttl: Turtle


class Reconciliation(Contract):
    ttl: Turtle
    conflicts: list[dict]
    fabric_projection_review: list[list[str]]
    sources: list[str] = Field(min_length=2, max_length=2)


class GenerateRequest(Contract):
    discovery: TableDraft | CorpusReport | Reconciliation | Annotated[list[ConceptProposal], Field(max_length=500)] | Turtle
    include_active_base: bool = Field(default=True, description="Include the serving ontology and use its profile by default")
    fabric_ttl: Turtle | None = None
    profile: ExtractionProfile | None = None


class GeneratedDraft(Contract):
    draft_sha256: str
    ontology_ttl: str
    profile: ExtractionProfile | None
    generation: dict = Field(description="Provenance, conflicts, draft status and candidate digest")


class ValidateRequest(Contract):
    ontology_ttl: Turtle
    profile: ExtractionProfile


class ValidatedBundle(Contract):
    candidate_sha256: str
    extraction_schema: dict
    shapes_ttl: str
    quality: dict


def _write_json(path: Path, value: Any) -> None:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    if len(raw) > 5_000_000:
        raise ValueError("Authoring artifact exceeds five megabytes")
    path.write_bytes(raw)


@contextmanager
def _authoring_input():
    # RDFLib syntax failures and malformed companion metadata originate in submitted content.
    try:
        with authoring_limits():
            yield
    except (SyntaxError, ParserError, KeyError, IndexError, TypeError, AssertionError) as exc:
        raise ValueError("Invalid ontology authoring input") from exc


def register_authoring(app, runtime, principal) -> None:
    from .ontology_release_api import save_draft

    router = APIRouter(prefix="/ontology/{knowledge_base}", tags=["Ontology authoring"])

    def steward(knowledge_base: str, caller=Depends(principal)):
        caller.require("Ontology.Steward", identifier(knowledge_base))
        return caller

    @router.post("/discover", response_model=CorpusReport, responses={
        502: {"description": "Discovery provider failed to return a usable proposal"},
        503: {"description": "Discovery model is unavailable in this runtime"},
    })
    def discover(body: DiscoverRequest, caller=Depends(steward)):
        """Propose evidence-grounded vocabulary from one or more Markdown sources."""
        if isinstance(runtime.pipeline.model, FixtureModel):
            raise HTTPException(503, "Markdown discovery requires a configured discovery model")
        active = runtime.pipeline.bundle
        config = DiscoveryConfig(namespace=body.namespace or active.profile.namespace,
                                 min_distinct_sources=body.min_distinct_sources)
        sources = [CorpusSource(source.source_id, source.markdown) for source in body.sources]
        try:
            with _authoring_input():
                report = discover_ontology_from_corpus(runtime.pipeline.model, sources, config, approved_ttl=active.ttl)
        except (IntegrationError, SchemaError) as exc:
            raise HTTPException(502, "Discovery provider did not return usable ontology proposals") from exc
        result = report.to_dict()
        if len(json.dumps(result, ensure_ascii=False).encode()) > MAX_BYTES:
            raise HTTPException(422, "Discovery report exceeds the generation input budget. Use a smaller corpus.")
        return result

    @router.post("/discover-table", response_model=TableDraft)
    def discover_table(body: TableRequest, caller=Depends(steward)):
        """Propose a vocabulary from CSV headers and observed column types."""
        with TemporaryDirectory(prefix="fusion-table-") as work, _authoring_input():
            root = Path(work)
            source = root / "source.csv"
            source.write_bytes(body.csv.encode("utf-8"))
            result = scaffold_csv(source, body.namespace, body.class_name, root / "draft")
            return TableDraft(ontology_ttl=(root / "draft/ontology.ttl").read_text(), columns=result)

    @router.post("/reconcile", response_model=Reconciliation)
    def reconcile(body: ReconcileRequest, caller=Depends(steward)):
        """Combine two Turtle vocabularies, retaining conflicts and projection review items."""
        with _authoring_input():
            return reconcile_ttl(body.corpus_ttl, body.fabric_ttl)

    @router.post("/generate", response_model=GeneratedDraft)
    def generate(knowledge_base: str, body: GenerateRequest, caller=Depends(steward)):
        """Generate and archive an immutable scoped draft for subsequent review."""
        with TemporaryDirectory(prefix="fusion-authoring-") as work, _authoring_input():
            root = Path(work)
            source = body.discovery
            if isinstance(source, str):
                discovery_path = root / "source.ttl"
                discovery_path.write_text(source, encoding="utf-8")
            elif isinstance(source, TableDraft):
                discovery_path = root / "ontology.ttl"
                discovery_path.write_text(source.ontology_ttl, encoding="utf-8")
                _write_json(root / "columns.json", source.columns.model_dump())
            else:
                discovery_path = root / "discovery.json"
                report = [p.model_dump() for p in source] if isinstance(source, list) else source.model_dump()
                _write_json(discovery_path, report)

            active = runtime.pipeline.bundle
            base_path = root / "active.ttl" if body.include_active_base else None
            if base_path:
                base_path.write_text(active.ttl, encoding="utf-8")
            fabric_path = root / "fabric.ttl" if body.fabric_ttl is not None else None
            if fabric_path:
                fabric_path.write_text(body.fabric_ttl, encoding="utf-8")
            profile = body.profile or (active.profile if body.include_active_base else None)
            profile_path = root / "profile.json" if profile else None
            if profile_path:
                _write_json(profile_path, profile.model_dump())

            draft = root / "draft"
            report = generate_ontology(discovery_path, draft, base_ttl=base_path, fabric_ttl=fabric_path,
                                       profile_path=profile_path)
            ttl = (draft / "ontology.ttl").read_text()
            generated_profile = json.loads((draft / "profile.json").read_text()) if (draft / "profile.json").exists() else None
            draft_sha = save_draft(runtime.pipeline.archive, caller.tenant_id, knowledge_base, ttl, generated_profile, report)
            return GeneratedDraft(draft_sha256=draft_sha, ontology_ttl=ttl, profile=generated_profile, generation=report)

    @router.post("/validate", response_model=ValidatedBundle)
    def validate(body: ValidateRequest, caller=Depends(steward)):
        """Compile the submitted vocabulary/profile into extraction schema and SHACL shapes."""
        with _authoring_input():
            bundle = OntologyBundle(body.ontology_ttl, body.profile)
            quality = run_quality(body.ontology_ttl)
            validate_application_profile(bundle.profile)
            return ValidatedBundle(candidate_sha256=bundle.sha256, extraction_schema=bundle.extraction_schema(),
                                   shapes_ttl=canonical_ttl(bundle.shapes()), quality=quality)

    app.include_router(router)
