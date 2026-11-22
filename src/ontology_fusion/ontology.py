"""RDF vocabulary preservation, extraction-contract compilation and governed release."""
from __future__ import annotations

import json
import os
from tempfile import TemporaryDirectory
from pathlib import Path

from rdflib import BNode, Graph, Literal, Namespace, OWL, RDF, RDFS, URIRef, XSD

from .application_profile import validate_application_profile
from .contracts import ConceptProposal, ExtractionProfile, Principal, ReviewRecord, digest
from .rdf_limits import check_authoring_graph, parser_graph
from .temporal import _iri

SH = Namespace("http://www.w3.org/ns/shacl#")
DT = {name: XSD[name] for name in ("string", "decimal", "integer", "boolean", "date")}


def parse_ttl(text: str) -> Graph:
    if len(text.encode()) > 5_000_000:
        raise ValueError("ontology exceeds configured 5 MB input budget")
    graph = parser_graph().parse(data=text, format="turtle")
    # Parsing never follows imports. Make unsupported external dependency explicit.
    if list(graph.triples((None, OWL.imports, None))):
        raise ValueError("external owl:imports must be vendored and reviewed before use")
    return graph


def canonical_ttl(graph: Graph) -> str:
    from rdflib.compare import to_canonical_graph
    check_authoring_graph(graph)
    return "\n".join(sorted(to_canonical_graph(graph).serialize(format="nt").strip().splitlines())) + "\n"


class OntologyBundle:
    """The profile is an explicit reviewed mapping, not an arbitrary OWL compiler."""

    def __init__(self, ttl: str, profile: ExtractionProfile):
        self.graph = parse_ttl(ttl)
        self.ttl = canonical_ttl(self.graph)
        self.profile = profile
        self.sha256 = digest({"ttl": self.ttl, "profile": profile.model_dump()})
        self._validate_profile()

    @classmethod
    def load(cls, folder: Path) -> "OntologyBundle":
        return cls((folder / "ontology.ttl").read_text(), ExtractionProfile.model_validate_json((folder / "profile.json").read_text()))

    def _validate_profile(self):
        for field in self.profile.fields:
            p, d = URIRef(field.predicate), URIRef(field.domain)
            if (p, RDF.type, OWL.DatatypeProperty) not in self.graph or (d, RDF.type, OWL.Class) not in self.graph:
                raise ValueError(f"undeclared predicate/domain for {field.name}")
            if set(self.graph.objects(p, RDFS.domain)) != {d} or set(self.graph.objects(p, RDFS.range)) != {DT[field.datatype]}:
                raise ValueError(f"profile disagrees with ontology domain/range for {field.name}")
        for relation in self.profile.relationships:
            p = URIRef(relation.predicate)
            if (p, RDF.type, OWL.ObjectProperty) not in self.graph:
                raise ValueError("undeclared relationship")
            if set(self.graph.objects(p, RDFS.domain)) != {URIRef(relation.domain)} or set(self.graph.objects(p, RDFS.range)) != {URIRef(relation.range)}:
                raise ValueError("relationship mapping disagrees with ontology")

    def extraction_schema(self) -> dict:
        props = {}
        for f in self.profile.fields:
            props[f.name] = {
                "type": "object", "additionalProperties": False,
                "description": f"{f.description} Predicate {f.predicate}; datatype {f.datatype}. Null if absent.",
                "properties": {
                    "value": {"type": ["string", "null"]},
                    "quote": {"type": ["string", "null"]},
                    "start": {"type": ["integer", "null"]},
                    "end": {"type": ["integer", "null"]},
                },
                "required": ["value", "quote", "start", "end"],
            }
        return {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)}

    def shapes(self) -> Graph:
        graph = Graph()
        for f in self.profile.fields:
            shape = URIRef(f"{f.predicate}/shape/{f.name}")
            prop = BNode(f.name)
            graph.add((shape, RDF.type, SH.NodeShape))
            graph.add((shape, SH.targetClass, URIRef(f.domain)))
            graph.add((shape, SH.property, prop))
            graph.add((prop, SH.path, URIRef(f.predicate)))
            graph.add((prop, SH.datatype, DT[f.datatype]))
            graph.add((prop, SH.maxCount, Literal(1)))
            if f.required:
                graph.add((prop, SH.minCount, Literal(1)))
        for relation in self.profile.relationships:
            shape, prop = URIRef(relation.predicate + "/shape"), BNode()
            graph.add((shape, RDF.type, SH.NodeShape))
            graph.add((shape, SH.targetClass, URIRef(relation.domain)))
            graph.add((shape, SH.property, prop))
            graph.add((prop, SH.path, URIRef(relation.predicate)))
            graph.add((prop, SH["class"], URIRef(relation.range)))
        return graph

    def validate_data(self, graph: Graph) -> tuple[bool, str]:
        from pyshacl import validate
        conforms, _, report = validate(graph, shacl_graph=self.shapes(), ont_graph=self.graph, inference="rdfs", advanced=False)
        return bool(conforms), str(report)

    def describe(self) -> dict:
        """Build the release summary shared by model prompts, HTTP and MCP."""
        return {"version": self.profile.version, "sha256": self.sha256,
                "fields": [f.model_dump() for f in self.profile.fields],
                "relationships": [r.model_dump() for r in self.profile.relationships]}


def reconcile_ttl(corpus_ttl: str, fabric_ttl: str) -> dict:
    """Preserve full IRIs and triples. Semantic conflicts require a steward's decision."""
    graphs = [parse_ttl(corpus_ttl), parse_ttl(fabric_ttl)]
    all_graph = Graph()
    conflicts = []
    for graph in graphs:
        all_graph += graph
    # Same local label NEVER makes two distinct IRIs equivalent.
    shared = set(graphs[0].subjects()) & set(graphs[1].subjects())
    for iri in sorted(shared, key=str):
        for predicate in (RDF.type, RDFS.domain, RDFS.range, RDFS.comment):
            left, right = (set(g.objects(iri, predicate)) for g in graphs)
            if left and right and left != right:
                conflicts.append({"iri": str(iri), "predicate": str(predicate), "left": sorted(map(str, left)), "right": sorted(map(str, right))})
    sensitive = []
    supported = {RDF.type, RDFS.domain, RDFS.range, RDFS.label, RDFS.comment, RDFS.subClassOf,
                 URIRef("http://www.w3.org/2004/02/skos/core#altLabel")}
    for triple in all_graph:
        if triple[1] not in supported or any(isinstance(x, BNode) for x in triple):
            sensitive.append([str(x) for x in triple])
    return {"ttl": canonical_ttl(all_graph), "conflicts": conflicts,
            "fabric_projection_review": sorted(sensitive),
            "sources": [digest(canonical_ttl(g).encode()) for g in graphs]}


def proposals_to_ttl(proposals: list[ConceptProposal]) -> str:
    graph = Graph()
    seen = set()
    for p in proposals:
        if p.iri in seen:
            raise ValueError("duplicate proposal IRI must be reconciled explicitly")
        seen.add(p.iri)
        uri = URIRef(_iri(p.iri))
        if p.kind == "Class" and (p.domain or p.range):
            raise ValueError("domain and range on a class proposal require explicit review")
        graph.add((uri, RDF.type, OWL[p.kind]))
        graph.add((uri, RDFS.label, Literal(p.label)))
        graph.add((uri, RDFS.comment, Literal(p.definition)))
        if p.kind != "Class":
            if not p.domain or not p.range:
                raise ValueError("properties require domain and range")
            graph.add((uri, RDFS.domain, URIRef(_iri(p.domain))))
            graph.add((uri, RDFS.range, URIRef(_iri(p.range))))
    return canonical_ttl(graph)


def _discovery_input(source: Path, base: Graph) -> tuple[str, dict]:
    """Read the existing single-document, corpus, reconciliation and Turtle artifacts."""
    raw = source.read_text()
    if source.suffix.lower() == ".ttl":
        columns = source.parent / "columns.json"
        if source.name == "ontology.ttl" and columns.exists():
            from .tabular_ontology import read_column_evidence
            return raw, read_column_evidence(columns, raw)
        companion = {"extensions.ttl": "discovery.json", "corpus.ttl": "proposals.json",
                     "proposal.ttl": "reconciliation.json"}.get(source.name)
        if companion and (source.parent / companion).exists():
            ttl, metadata = _discovery_input(source.parent / companion, base)
            if canonical_ttl(parse_ttl(raw)) != canonical_ttl(parse_ttl(ttl)):
                raise ValueError("Turtle disagrees with its accompanying discovery report")
            metadata["companion_sha256"] = digest((source.parent / companion).read_bytes())
            return ttl, metadata
        return raw, {"conflicts": [], "discovery_format": "standalone_turtle",
                     "provenance": "Imported RDF vocabulary. Discovery evidence and decisions were not supplied."}
    data = json.loads(raw)
    if isinstance(data, list):
        proposals = [ConceptProposal.model_validate(p) for p in data]
        return proposals_to_ttl(proposals), {"conflicts": [], "proposals": data,
                                              "discovery_format": "single_document"}
    if not isinstance(data, dict) or not isinstance(data.get("conflicts"), list):
        raise ValueError("expected proposals.json, discovery.json, reconciliation.json or Turtle")
    if "extensions" in data:
        expected = data.get("approved_ttl_sha256")
        if expected and expected != digest(canonical_ttl(base).encode()):
            raise ValueError("supply the same base ontology that was used for discovery")
        for iri in data["existing_matches"]:
            if not any(base.triples((URIRef(iri), None, None))):
                raise ValueError("base ontology must contain the existing discovery matches")
        extensions = [ConceptProposal.model_validate(p) for p in data["extensions"]]
        ttl = proposals_to_ttl(extensions)
        if canonical_ttl(parse_ttl(data["proposed_ttl"])) != ttl:
            raise ValueError("discovery Turtle disagrees with the extension proposals")
        return ttl, {k: data[k] for k in ("proposals", "extensions", "conflicts", "unsupported",
                                           "existing_matches", "coverage")} | {"discovery_format": "corpus"}
    if "ttl" in data and "fabric_projection_review" in data:
        return data["ttl"], {"conflicts": data["conflicts"], "discovery_format": "reconciliation",
                             "reconciliation_sources": data["sources"]}
    raise ValueError("unrecognized discovery or reconciliation report")


def generate_ontology(discovery: Path, destination: Path, *, base_ttl: Path | None = None,
                      fabric_ttl: Path | None = None, profile_path: Path | None = None) -> dict:
    """Assemble a reviewable draft without publishing a release or deriving field mappings."""
    if destination.exists():
        raise FileExistsError("choose a new output directory for the ontology draft")
    base = parse_ttl(base_ttl.read_text()) if base_ttl else Graph()
    discovered, provenance = _discovery_input(discovery, base)
    merged = reconcile_ttl(canonical_ttl(base), discovered)
    conflicts = provenance["conflicts"] + merged["conflicts"]
    if fabric_ttl:
        merged = reconcile_ttl(merged["ttl"], fabric_ttl.read_text())
        conflicts.extend(merged["conflicts"])
    graph = parse_ttl(merged["ttl"])
    if not graph and not conflicts:
        raise ValueError("no vocabulary to generate; supply supported proposals or a base ontology")
    bundle = None
    if profile_path and not conflicts:
        profile = ExtractionProfile.model_validate_json(profile_path.read_text())
        bundle = OntologyBundle(merged["ttl"], profile)
        validate_application_profile(profile)
    inputs = {"discovery": discovery, "base": base_ttl, "fabric": fabric_ttl, "profile": profile_path}
    report = {**provenance, "status": "conflicts_require_review" if conflicts else "review_required",
              "conflicts": conflicts, "input_sha256": {k: digest(v.read_bytes()) for k, v in inputs.items() if v},
              "triple_count": len(graph), "ontology_sha256": digest(merged["ttl"].encode()),
              "candidate_sha256": bundle.sha256 if bundle else None,
              "fabric_projection_review": merged["fabric_projection_review"]}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".ontology-draft-") as work:
        draft = Path(work) / "draft"
        draft.mkdir()
        (draft / "ontology.ttl").write_text(merged["ttl"])
        (draft / "generation.json").write_text(json.dumps(report, indent=2))
        if bundle:
            (draft / "profile.json").write_text(bundle.profile.model_dump_json(indent=2))
            (draft / "shapes.ttl").write_text(canonical_ttl(bundle.shapes()))
            (draft / "extraction.schema.json").write_text(json.dumps(bundle.extraction_schema(), indent=2))
        draft.rename(destination)
    return report


def release_bundle(bundle: OntologyBundle, review: ReviewRecord, principal: Principal,
                   knowledge_base: str, destination: Path, conflicts: list, *,
                   base: OntologyBundle | None = None, change_review_dir: Path | None = None) -> dict:
    principal.require("Ontology.Steward", knowledge_base)
    if conflicts or review.candidate_sha256 != bundle.sha256 or review.decision != "approve":
        raise ValueError("release requires conflict-free approval of the exact bundle digest")
    validate_application_profile(bundle.profile)
    review_digest = getattr(review, "change_review_sha256", None)
    if any(value is not None for value in (review_digest, base, change_review_dir)):
        if review_digest is None or base is None or change_review_dir is None:
            raise ValueError("A reviewed change requires the baseline, review directory and steward's change_review_sha256")
        from .change_review import verify_change
        verify_change(base, bundle, change_review_dir, expected_sha256=review_digest)
    manifest = {"version": bundle.profile.version, "sha256": bundle.sha256,
                "reviewer": principal.subject_id, "tenant": principal.tenant_id,
                "knowledge_base": knowledge_base, "review": review.model_dump(exclude_none=True)}
    if base is not None:
        manifest["base_sha256"] = base.sha256
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Existing releases are immutable; writing into a unique temporary directory avoids partial release reads.
    import tempfile
    import shutil
    tmp = Path(tempfile.mkdtemp(dir=destination.parent, prefix=".release-"))
    try:
        (tmp / "ontology.ttl").write_text(bundle.ttl)
        (tmp / "profile.json").write_text(bundle.profile.model_dump_json(indent=2))
        (tmp / "shapes.ttl").write_text(canonical_ttl(bundle.shapes()))
        (tmp / "extraction.schema.json").write_text(json.dumps(bundle.extraction_schema(), indent=2))
        (tmp / "manifest.json").write_text(json.dumps(manifest, indent=2))
        if destination.exists():
            raise FileExistsError("ontology release already exists")
        os.rename(tmp, destination)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return manifest
