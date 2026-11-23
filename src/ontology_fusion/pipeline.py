"""Recoverable ingestion, evidence-bound review, fact commit and graph export."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import json

from rdflib import Graph, Literal, RDF, URIRef, XSD

from .application_profile import validate_application_profile
from .archive import Archive, put_json, read_json
from .contracts import Extraction, FieldObservation, Principal, ReviewRecord, digest, identifier
from .extraction import grounded_extract, recover_missing_fields, validate_lexical
from .graph import build_dataset, snapshot_graph
from .integrations.http import IntegrationError
from .document_visibility import scoped
from .ontology import OntologyBundle, canonical_ttl
from .temporal import Evidence, FactInput, FactSlot, Scope, iso, utc
from .telemetry import traced


def scope_prefix(scope: Scope) -> str:
    return f"tenants/{identifier(scope.tenant_id)}/knowledge/{identifier(scope.knowledge_base_id)}/submissions/{identifier(scope.submission_id)}"


def read_optional(archive: Archive, key: str):
    try:
        return read_json(archive, key)
    except FileNotFoundError:
        return None
    except Exception as exc:
        # Azure storage has a different missing-object exception; all other failures propagate.
        if type(exc).__name__ == "ResourceNotFoundError":
            return None
        raise


def fact_from_dict(data: dict) -> FactInput:
    return FactInput(slot=FactSlot(**data["slot"]), value=data["value"], valid_from=data["valid_from"],
                     valid_to=data["valid_to"], evidence=tuple(Evidence(**e) for e in data["evidence"]),
                     ontology_version=data["ontology_version"])


def entity_ids(scope: Scope, bundle: OntologyBundle, fields: dict) -> dict[str, str]:
    identity = fields[bundle.profile.identity_field].value
    if not identity:
        raise ValueError("source lacks required stable business identity")
    # Exact controlled key within scope. No fuzzy/global entity linking is implied.
    return {f.domain: "urn:ontology-fusion:entity:" + digest([scope.key, f.domain, identity]) for f in bundle.profile.fields}


def extraction_facts(scope: Scope, bundle: OntologyBundle, result: Extraction) -> tuple[list[FactInput], Graph]:
    if result.errors or result.ontology_sha256 != bundle.sha256:
        raise ValueError("extraction errors or a mismatched ontology release require new review")
    ids = entity_ids(scope, bundle, result.fields)
    start = result.fields["effectiveDate"].value + "T00:00:00Z"
    end = result.fields["expiryDate"].value + "T00:00:00Z"
    if utc(start) >= utc(end):
        raise ValueError("policy interval must be nonempty")
    graph, facts = Graph(), []
    first_evidence = None
    for field in bundle.profile.fields:
        obs = result.fields[field.name]
        if obs.value is None:
            continue
        # Profile qualifiers are reviewed constants. Reject contradictory source currency.
        if "currency" in field.qualifiers and result.fields.get("currency") and result.fields["currency"].value != field.qualifiers["currency"]:
            raise ValueError("source currency disagrees with this reviewed extraction profile")
        evidence = Evidence(result.document_id, f"markdown:char:{obs.start}-{obs.end}", obs.quote,
                            result.markdown_sha256, "document")
        first_evidence = first_evidence or evidence
        datatype = str(XSD[field.datatype])
        fact = FactInput(FactSlot(ids[field.domain], field.predicate, field.qualifiers),
                         {"value": obs.value, "datatype": datatype}, start, end, (evidence,), bundle.profile.version)
        facts.append(fact)
        graph.add((URIRef(ids[field.domain]), URIRef(field.predicate), Literal(obs.value, datatype=URIRef(datatype))))
    for cls, entity in ids.items():
        facts.append(FactInput(FactSlot(entity, str(RDF.type), object_entity=cls), cls, start, end, (first_evidence,), bundle.profile.version))
        graph.add((URIRef(entity), RDF.type, URIRef(cls)))
    for rel in bundle.profile.relationships:
        obj = ids[rel.range]
        facts.append(FactInput(FactSlot(ids[rel.domain], rel.predicate, object_entity=obj), obj, start, end, (first_evidence,), bundle.profile.version))
        graph.add((URIRef(ids[rel.domain]), URIRef(rel.predicate), URIRef(obj)))
    valid, report = bundle.validate_data(graph)
    if not valid:
        raise ValueError("SHACL validation failed: " + report)
    return facts, graph


class Pipeline:
    def __init__(self, bundle: OntologyBundle, archive: Archive, fact_store, parser, model,
                 *, analyzer_id: str = "ontology-fusion-layout-v1", replica: Archive | None = None,
                 clock=None, recovery_passes: int = 0, parser_revision: str | None = None):
        validate_application_profile(bundle.profile)
        self.bundle, self.archive, self.store, self.parser, self.model = bundle, archive, fact_store, parser, model
        self.analyzer_id, self.replica = analyzer_id, replica
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        if not 0 <= recovery_passes <= 3:
            raise ValueError("recovery_passes must be between zero and three")
        self.recovery_passes = recovery_passes
        self.parser_revision = identifier(parser_revision) if parser_revision else None

    def _first_json(self, key: str, value: dict) -> dict:
        """Use the first completed immutable artifact when staging requests overlap."""
        try:
            put_json(self.archive, key, value)
        except (ValueError, IntegrationError):
            winner = read_optional(self.archive, key)
            if winner is None:
                raise
            return winner
        return value

    def _parse_document(self, shared_key: str | None, content: bytes, content_type: str) -> dict:
        checkpoint = read_optional(self.archive, shared_key) if shared_key else None
        if checkpoint is None:
            result = self.parser.analyze_bytes(self.analyzer_id, content, content_type)
            parsed = {"markdown": result.markdown, "response": result.raw_response}
            if shared_key is None:
                return parsed
            # Concurrent first requests can both reach the analyzer. Immutable publication selects one result.
            checkpoint = self._first_json(shared_key, {"parsed": parsed, "sha256": digest([shared_key, parsed])})
        if not isinstance(checkpoint, dict) or checkpoint.get("sha256") != digest([shared_key, checkpoint.get("parsed")]):
            raise ValueError("Document parse checkpoint integrity failed")
        return checkpoint["parsed"]

    @traced("document.stage")
    def stage(self, principal: Principal, knowledge_base: str, submission_id: str, document_id: str,
              content: bytes, content_type: str) -> dict:
        scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Ingest", document_id=document_id)
        if not content or len(content) > 25 * 1024 * 1024:
            raise ValueError("document must contain 1 byte to 25 MiB")
        source_sha = digest(content)
        run_identity = [scope.key, document_id, source_sha, self.bundle.sha256, self.analyzer_id, self.recovery_passes]
        shared_key = None
        if self.parser_revision:
            parse_id = digest([source_sha, content_type, self.analyzer_id, self.parser_revision])
            shared_key = f"{scope_prefix(scope)}/documents/{document_id}/parses/{parse_id}.json"
            run_identity.append(parse_id)
        run_id = digest(run_identity)
        base = f"{scope_prefix(scope)}/runs/{run_id}"
        cached = read_optional(self.archive, base + "/candidate.json")
        if cached is not None:
            cached = self._checked_candidate(scope, run_id, cached)
            if self.replica:
                self.replicate_run(scope, run_id)
            return cached
        self.archive.put_immutable(base + "/raw/source", content, content_type)
        parsed_key = base + "/raw/content-understanding.json"
        parsed = read_optional(self.archive, parsed_key)
        if parsed is None:
            parsed = self._first_json(parsed_key, self._parse_document(shared_key, content, content_type))
        if (not isinstance(parsed, dict) or not isinstance(parsed.get("markdown"), str)
                or not isinstance(parsed.get("response"), dict)):
            raise ValueError("Invalid document parse checkpoint")
        markdown_bytes = parsed["markdown"].encode()
        self.archive.put_immutable(base + "/raw/content.md", markdown_bytes, "text/markdown")
        extracted_key = base + "/extracted/fields.json"
        extracted = read_optional(self.archive, extracted_key)
        if extracted is None:
            result = grounded_extract(self.model, parsed["markdown"], content, document_id, self.bundle)
            if self.recovery_passes:
                result = recover_missing_fields(self.model, parsed["markdown"], result, self.bundle,
                                                max_passes=self.recovery_passes)
            extracted = self._first_json(extracted_key, result.model_dump())
        result = Extraction.model_validate(extracted)
        if (result.document_id != document_id or result.source_sha256 != source_sha
                or result.markdown_sha256 != digest(markdown_bytes) or result.ontology_sha256 != self.bundle.sha256):
            raise ValueError("Extraction checkpoint does not describe this document and ontology")
        errors = list(result.errors)
        facts = []
        if not errors:
            try:
                facts, graph = extraction_facts(scope, self.bundle, result)
                self.archive.put_immutable(base + "/extracted/candidate.ttl", canonical_ttl(graph).encode(), "text/turtle")
            except ValueError as exc:
                errors.append(str(exc))
        body = {"run_id": run_id, "scope": asdict(scope), "document_id": document_id,
                "ontology_sha256": self.bundle.sha256, "ontology_version": self.bundle.profile.version,
                "source_sha256": source_sha, "markdown_sha256": result.markdown_sha256,
                "fields_key": extracted_key, "markdown_key": base + "/raw/content.md",
                "facts": [f.to_dict() for f in facts],
                "expected_revisions": [self.store.revision(scope, f.slot) for f in facts],
                "errors": errors, "status": "blocked" if errors else "review_required"}
        body["candidate_sha256"] = digest(body)
        body = self._checked_candidate(scope, run_id, self._first_json(base + "/candidate.json", body))
        if self.replica:
            self.replicate_run(scope, run_id)
        return body

    def candidate(self, scope: Scope, run_id: str) -> dict:
        identifier(run_id)
        candidate = read_json(self.archive, f"{scope_prefix(scope)}/runs/{run_id}/candidate.json")
        return self._checked_candidate(scope, run_id, candidate)

    @staticmethod
    def _checked_candidate(scope: Scope, run_id: str, candidate: dict) -> dict:
        if not isinstance(candidate, dict) or candidate.get("scope") != asdict(scope) or candidate.get("run_id") != run_id:
            raise ValueError("candidate integrity or scope mismatch")
        check = dict(candidate)
        expected = check.pop("candidate_sha256", None)
        if digest(check) != expected:
            raise ValueError("candidate integrity or scope mismatch")
        return candidate

    @traced("fact.review_and_commit")
    def approve(self, principal: Principal, knowledge_base: str, submission_id: str,
                run_id: str, review: ReviewRecord) -> dict:
        scope = scoped(principal, knowledge_base, submission_id, "Fact.Approver")
        body = self.candidate(scope, run_id)
        if body["candidate_sha256"] != review.candidate_sha256 or body["ontology_sha256"] != self.bundle.sha256:
            raise ValueError("review is stale: approve the exact current candidate and ontology digest")
        if body["errors"]:
            raise ValueError("blocked candidate cannot be approved")
        base = f"{scope_prefix(scope)}/runs/{run_id}"
        decision = read_optional(self.archive, base + "/review.json")
        record = {"review": review.model_dump(), "reviewer": principal.subject_id, "tenant_id": principal.tenant_id}
        if decision is None:
            decision = {**record, "recorded_at": iso(self.clock())}
            put_json(self.archive, base + "/review.json", decision)
        elif any(decision[k] != v for k, v in record.items()):
            raise ValueError("candidate already has a different immutable review")
        if review.decision == "reject":
            return {"run_id": run_id, "status": "rejected"}
        facts = [fact_from_dict(f) for f in body["facts"]]
        results = self.store.commit_many(scope, facts, recorded_at=decision["recorded_at"],
                                         command_id=run_id, expected_revisions=body["expected_revisions"])
        result = {"run_id": run_id, "status": "committed", "fact_count": len(results),
                  "version_ids": [vid for r in results for vid in r.version_ids]}
        put_json(self.archive, base + "/commit.json", result)
        if body.get("feedback_id"):
            resolution = {"feedback_id": body["feedback_id"], "status": "resolved", "resolution": "approved_fact_correction",
                          "run_id": run_id, "reviewer": principal.subject_id, "recorded_at": decision["recorded_at"],
                          "version_ids": result["version_ids"]}
            resolution_key = f"{scope_prefix(scope)}/feedback/{identifier(body['feedback_id'])}/resolution.json"
            put_json(self.archive, resolution_key, resolution)
            if self.replica:
                put_json(self.replica, resolution_key, resolution)
        if self.replica:
            put_json(self.replica, base + "/review.json", decision)
            put_json(self.replica, base + "/commit.json", result)
        return result

    @traced("fact.stage_correction")
    def stage_correction(self, principal: Principal, knowledge_base: str, submission_id: str,
                         original_run: str, field_name: str, value: str, quote: str,
                         valid_from: str, feedback_id: str | None = None) -> dict:
        scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Ingest")
        if feedback_id:
            identifier(feedback_id)
            feedback = read_json(self.archive, f"{scope_prefix(scope)}/feedback/{feedback_id}.json")
            if feedback["request"]["category"] not in ("wrong_fact", "missing_fact"):
                raise ValueError("only fact feedback can produce a fact correction")
        original = self.candidate(scope, original_run)
        commit_receipt = read_optional(self.archive, f"{scope_prefix(scope)}/runs/{identifier(original_run)}/commit.json")
        if not commit_receipt or commit_receipt.get("status") != "committed":
            raise ValueError("corrections require an already committed original extraction")
        if original["ontology_sha256"] != self.bundle.sha256:
            raise ValueError("original extraction must be revalidated against the new ontology release")
        field = next((f for f in self.bundle.profile.fields if f.name == field_name), None)
        if field is None:
            raise ValueError("correction predicate must exist in approved ontology")
        if field_name in {self.bundle.profile.identity_field, "effectiveDate", "expiryDate", "currency", "coverageType"}:
            raise ValueError("identity, interval and qualifier changes require a new extraction and entity-mapping review")
        validate_lexical(value, field.datatype)
        markdown = self.archive.read(original["markdown_key"]).decode()
        if not quote or quote not in markdown:
            raise ValueError("correction requires verbatim source evidence")
        old = next(fact_from_dict(f) for f in original["facts"] if f["slot"]["predicate"] == field.predicate)
        if self.store.revision(scope, old.slot) == 0:
            raise ValueError("correction requires an existing canonical FactSlot")
        if utc(valid_from) < old.valid_from or (old.valid_to and utc(valid_from) >= old.valid_to):
            raise ValueError("correction effective date outside original policy interval")
        start = markdown.index(quote)
        evidence = Evidence(original["document_id"], f"markdown:char:{start}-{start + len(quote)}", quote,
                            digest(markdown.encode()), "document")
        fact = FactInput(old.slot, {"value": value, "datatype": str(XSD[field.datatype])}, valid_from, old.valid_to,
                         (evidence,), self.bundle.profile.version)
        history = self.store.history(scope)
        known = max((v.recorded_from for v in history), default=utc(self.clock()))
        prospective = snapshot_graph(scope, history, valid_at=valid_from, known_at=known, ontology=self.bundle.graph)
        prospective.remove((URIRef(old.slot.subject), URIRef(old.slot.predicate), None))
        prospective.add((URIRef(old.slot.subject), URIRef(old.slot.predicate), Literal(value, datatype=XSD[field.datatype])))
        valid, report = self.bundle.validate_data(prospective)
        if not valid:
            raise ValueError("prospective corrected graph fails SHACL: " + report)
        body = {**{k: original[k] for k in ("scope", "document_id", "source_sha256", "markdown_sha256", "fields_key", "markdown_key")},
                "ontology_sha256": self.bundle.sha256, "ontology_version": self.bundle.profile.version,
                "facts": [fact.to_dict()], "expected_revisions": [self.store.revision(scope, fact.slot)],
                "feedback_id": feedback_id, "errors": [], "status": "review_required"}
        run_id = digest(body)
        body["run_id"] = run_id
        body["candidate_sha256"] = digest(body)
        put_json(self.archive, f"{scope_prefix(scope)}/runs/{run_id}/candidate.json", body)
        return body

    def attach_fabric(self, principal: Principal, knowledge_base: str, submission_id: str,
                      snapshot: dict, bindings: dict) -> dict:
        scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Ingest")
        if snapshot.get("tenant_id") != scope.tenant_id or snapshot.get("submission_id") != scope.submission_id or snapshot.get("knowledge_base") != scope.knowledge_base_id:
            raise ValueError("Fabric snapshot must carry the exact authorized source scope")
        utc(snapshot["captured_at"])
        known_fields = {f.name for f in self.bundle.profile.fields}
        if set(bindings["columns"].values()) - known_fields:
            raise ValueError("Fabric mapping references unknown ontology fields")
        names = list(bindings["columns"].values())
        if len(set(names)) != len(names) or names.count(self.bundle.profile.identity_field) != 1:
            raise ValueError("Fabric mappings must be unique and contain the identity field exactly once")
        if not snapshot.get("rows") or len(snapshot["rows"]) > 100:
            raise ValueError("bounded Fabric snapshot must contain 1..100 rows")
        for row in snapshot["rows"]:
            if not isinstance(row, dict):
                raise ValueError("Fabric rows must be objects")
            for column, name in bindings["columns"].items():
                field = next(f for f in self.bundle.profile.fields if f.name == name)
                value = row.get(column)
                if value is None and field.required:
                    raise ValueError("Fabric row is missing a required field")
                if value is not None:
                    validate_lexical(str(value), field.datatype)
        body = {"snapshot": snapshot, "bindings": bindings, "ontology_sha256": self.bundle.sha256}
        key = f"{scope_prefix(scope)}/fabric/{digest(body)}.json"
        put_json(self.archive, key, body)
        if self.replica:
            put_json(self.replica, key, body)
        return {"key": key, "sha256": digest(body)}

    @traced("graph.project")
    def project(self, scope: Scope, valid_at: str, known_at: str) -> dict:
        history = self.store.history(scope)
        dataset = build_dataset(scope, history, self.bundle.graph)
        snapshot = snapshot_graph(scope, history, valid_at=valid_at, known_at=known_at, ontology=self.bundle.graph,
                                  include_future_closures=False)
        version = digest([self.bundle.sha256, [v.to_dict() for v in history]])
        base = f"{scope_prefix(scope)}/graph/{version}"
        # Canonical N-Quads are deterministic even if RDFlib serializes graph order differently.
        from .worker import canonical_nquads
        nq = canonical_nquads(dataset)
        self.archive.put_immutable(base + "/history.nq", nq, "application/n-quads")
        # Previously published diagnostic snapshots may contain later closure metadata.
        # Keep their immutable paths distinct from exports that show only what was then known.
        snapshot_key = base + "/" + digest(["as-known-v2", valid_at, known_at]) + ".ttl"
        self.archive.put_immutable(snapshot_key, canonical_ttl(snapshot).encode(), "text/turtle")
        if self.replica:
            self.replica.put_immutable(base + "/history.nq", nq, "application/n-quads")
            self.replica.put_immutable(snapshot_key, canonical_ttl(snapshot).encode(), "text/turtle")
        return {"history_key": base + "/history.nq", "snapshot_key": snapshot_key, "snapshot_triples": len(snapshot), "fact_versions": len(history)}

    @traced("fabric.stage")
    def stage_fabric(self, principal: Principal, knowledge_base: str, submission_id: str,
                     snapshot: dict, bindings: dict) -> dict:
        """Map a typed Fabric row to the same ontology and review queue without invoking an LLM."""
        scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Ingest")
        attached = self.attach_fabric(principal, knowledge_base, submission_id, snapshot, bindings)
        if len(snapshot["rows"]) != 1:
            raise ValueError("this extraction profile requires one policy/coverage row per submission")
        row = snapshot["rows"][0]
        raw = json.dumps(snapshot, sort_keys=True, indent=2).encode()
        markdown = json.dumps(row, sort_keys=True, indent=2)
        fields = {}
        for column, name in bindings["columns"].items():
            value = row.get(column)
            if value is None:
                fields[name] = FieldObservation(value=None, quote=None, start=None, end=None)
                continue
            quote = json.dumps(column) + ": " + json.dumps(value)
            start = markdown.index(quote)
            fields[name] = FieldObservation(value=str(value), quote=quote, start=start, end=start + len(quote))
        for f in self.bundle.profile.fields:
            if f.name not in fields:
                fields[f.name] = FieldObservation(value=None, quote=None, start=None, end=None)
                if f.required:
                    raise ValueError("Fabric mapping omits a required ontology field")
        extracted = Extraction(document_id=snapshot["source"], source_sha256=digest(raw), markdown_sha256=digest(markdown.encode()),
                               ontology_sha256=self.bundle.sha256, fields=fields)
        facts, graph = extraction_facts(scope, self.bundle, extracted)
        mapped = []
        current = self.store.history(scope)
        for fact in facts:
            evidence = tuple(Evidence(e.source_id, "fabric:row:0;" + e.locator, e.quote, e.sha256, "fabric") for e in fact.evidence)
            # Preserve corroborating evidence only for the exact same slot/value/valid interval.
            for existing in current:
                if existing.recorded_to is None and existing.slot == fact.slot and existing.value == fact.value and existing.valid_from == fact.valid_from and existing.valid_to == fact.valid_to:
                    evidence = tuple(dict.fromkeys((*existing.evidence, *evidence)))
            mapped.append(FactInput(fact.slot, fact.value, fact.valid_from, fact.valid_to, evidence, fact.ontology_version))
        run_id = digest(["fabric", attached["sha256"], self.bundle.sha256])
        base = f"{scope_prefix(scope)}/runs/{run_id}"
        cached = read_optional(self.archive, base + "/candidate.json")
        if cached:
            return self.candidate(scope, run_id)
        self.archive.put_immutable(base + "/raw/source", raw, "application/json")
        self.archive.put_immutable(base + "/raw/content.md", markdown.encode(), "text/markdown")
        put_json(self.archive, base + "/raw/content-understanding.json", {"markdown": markdown, "response": {"mode": "structured_fabric_mapping", "source": snapshot["source"]}})
        put_json(self.archive, base + "/extracted/fields.json", extracted.model_dump())
        self.archive.put_immutable(base + "/extracted/candidate.ttl", canonical_ttl(graph).encode(), "text/turtle")
        body = {"run_id": run_id, "scope": asdict(scope), "document_id": snapshot["source"],
                "ontology_sha256": self.bundle.sha256, "ontology_version": self.bundle.profile.version,
                "source_sha256": digest(raw), "markdown_sha256": extracted.markdown_sha256,
                "fields_key": base + "/extracted/fields.json", "markdown_key": base + "/raw/content.md",
                "facts": [f.to_dict() for f in mapped], "expected_revisions": [self.store.revision(scope, f.slot) for f in mapped],
                "fabric_snapshot_key": attached["key"], "errors": [], "status": "review_required"}
        body["candidate_sha256"] = digest(body)
        put_json(self.archive, base + "/candidate.json", body)
        if self.replica:
            self.replicate_run(scope, run_id)
        return body

    def replicate_run(self, scope: Scope, run_id: str):
        if not self.replica:
            raise ValueError("OneLake replica is not configured")
        base = f"{scope_prefix(scope)}/runs/{identifier(run_id)}"
        for path, ctype in (("raw/source", "application/octet-stream"), ("raw/content.md", "text/markdown"),
                            ("raw/content-understanding.json", "application/json"), ("extracted/fields.json", "application/json"),
                            ("candidate.json", "application/json")):
            self.replica.put_immutable(base + "/" + path, self.archive.read(base + "/" + path), ctype)
