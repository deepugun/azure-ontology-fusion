"""Executable application/security cases using one submission and its Fabric row.

Negative cases mutate that same fixture or inject failures; they are not extra
sample submissions. Azure network calls are never replaced with claimed live
successes: only the explicitly local replay composition is exercised here.
"""

import asyncio
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest

from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
import jwt
from rdflib import Literal, URIRef, XSD

from ontology_fusion.api import create_app
from ontology_fusion.auth import EntraVerifier, demo_principal
from ontology_fusion.contracts import ChatRequest, FeedbackRequest, ReviewRecord
from ontology_fusion.demo import run_demo
from ontology_fusion.extraction import grounded_extract
from ontology_fusion.fixtures import FixtureModel
from ontology_fusion.ontology import OntologyBundle, parse_ttl, reconcile_ttl, release_bundle
from ontology_fusion.pipeline import extraction_facts, scope_prefix
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope, TemporalConflict


PROJECT = Path(__file__).resolve().parents[1]
SAMPLE = PROJECT / "examples/submission"
SCOPE = Scope("demo-tenant", "insurance", "submission-001")
QUOTE = "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01."


def request(**updates):
    value = dict(knowledge_base="insurance", submission_id="submission-001",
                 question="What is the each occurrence limit?", valid_at="2026-08-01T00:00:00Z",
                 known_at="2026-11-20T00:00:00Z")
    return ChatRequest(**(value | updates))


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.output = Path(self.temp.name)
        self.runtime = create_runtime(PROJECT, self.output)
        self.pipeline, self.principal = self.runtime.pipeline, demo_principal()
        self.pipeline.clock = lambda: "2026-11-01T00:00:00Z"
        self.raw = (SAMPLE / "submission.md").read_bytes()
        self.expected = json.loads((SAMPLE / "expected-fields.json").read_text())
        self.snapshot = json.loads((SAMPLE / "fabric-snapshot.json").read_text())
        self.bindings = json.loads((PROJECT / "ontology/baseline/fabric-bindings.json").read_text())

    def tearDown(self):
        self.pipeline.store.close()
        self.temp.cleanup()

    def stage(self):
        return self.pipeline.stage(self.principal, "insurance", "submission-001", "submission-001", self.raw, "text/markdown")

    def approve(self, candidate):
        return self.pipeline.approve(self.principal, "insurance", "submission-001", candidate["run_id"],
            ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve", rationale="Fixture reviewer verified the exact source evidence."))

    def ready(self):
        candidate = self.stage()
        self.approve(candidate)
        return candidate

    def test_complete_demo_proves_three_bitemporal_answers_and_real_graph(self):
        report = run_demo(PROJECT, self.output / "complete-demo")
        self.assertEqual(report["sample_count"], 1)
        self.assertFalse(report["live_services_called"])
        self.assertEqual(report["temporal_checks"], {
            "past_knowledge_august_limit": "2000000", "current_knowledge_august_limit": "3000000",
            "current_knowledge_march_limit": "2000000"})
        self.assertGreater(report["graph"]["snapshot_triples"], 50)
        self.assertEqual(run_demo(PROJECT, self.output / "complete-demo"), report)

    def test_stage_keeps_raw_markdown_fields_separate_and_approval_is_idempotent(self):
        candidate = self.stage()
        self.assertEqual(candidate["status"], "review_required")
        self.assertEqual(self.pipeline.store.history(SCOPE), [])
        base = f"{scope_prefix(SCOPE)}/runs/{candidate['run_id']}"
        self.assertEqual(self.pipeline.archive.read(base + "/raw/source"), self.raw)
        self.assertEqual(self.pipeline.archive.read(base + "/raw/content.md"), self.raw)
        fields = json.loads(self.pipeline.archive.read(base + "/extracted/fields.json"))
        self.assertEqual(fields["fields"]["eachOccurrenceLimit"]["value"], "2000000")
        first = self.approve(candidate)
        second = self.approve(candidate)
        self.assertEqual(first, second)
        self.assertEqual(first["fact_count"], 13)
        self.assertEqual(len(self.pipeline.store.history(SCOPE)), 13)
        self.assertEqual(len(self.pipeline.store.pending_outbox(SCOPE)), 13)

    def test_review_requires_exact_candidate_and_current_ontology_digest(self):
        candidate = self.stage()
        with self.assertRaisesRegex(ValueError, "stale"):
            self.pipeline.approve(self.principal, "insurance", "submission-001", candidate["run_id"],
                ReviewRecord(candidate_sha256="0" * 64, decision="approve", rationale="Intentionally stale fixture digest."))
        profile = self.pipeline.bundle.profile.model_copy(deep=True, update={"version": "1.0.1"})
        self.pipeline.bundle = OntologyBundle(self.pipeline.bundle.ttl, profile)
        with self.assertRaisesRegex(ValueError, "stale"):
            self.approve(candidate)
        self.assertEqual(self.pipeline.store.history(SCOPE), [])

    def test_tampered_cached_candidate_is_rejected_before_reuse(self):
        candidate = self.stage()
        key = f"{scope_prefix(SCOPE)}/runs/{candidate['run_id']}/candidate.json"
        path = self.pipeline.archive.root / key
        tampered = json.loads(path.read_text())
        tampered["facts"][0]["value"] = "forged"
        path.write_text(json.dumps(tampered))
        with self.assertRaisesRegex(ValueError, "integrity"):
            self.stage()
        self.assertEqual(self.pipeline.store.history(SCOPE), [])

    def test_invalid_exact_llm_span_blocks_review_and_never_creates_facts(self):
        delegate = FixtureModel(self.expected)
        class BadModel:
            def complete_json(inner, **kwargs):
                result = delegate.complete_json(**kwargs)
                result["eachOccurrenceLimit"]["quote"] += " invented quote"
                return result
        self.pipeline.model = BadModel()
        candidate = self.stage()
        self.assertEqual(candidate["status"], "blocked")
        self.assertTrue(any("evidence span" in error for error in candidate["errors"]))
        with self.assertRaisesRegex(ValueError, "blocked"):
            self.approve(candidate)
        self.assertEqual(self.pipeline.store.history(SCOPE), [])

    def test_full_document_chunking_reaches_last_page(self):
        markdown = ("\nPage padding from the same submission.\n" * 500) + self.raw.decode()
        class CountingModel(FixtureModel):
            calls = 0
            def complete_json(inner, **kwargs):
                inner.calls += 1
                return super().complete_json(**kwargs)
        model = CountingModel(self.expected)
        result = grounded_extract(model, markdown, self.raw, "submission-001", self.pipeline.bundle)
        self.assertGreater(model.calls, 1)
        self.assertEqual(result.errors, [])
        self.assertEqual(result.fields["eachOccurrenceLimit"].value, "2000000")
        self.assertGreater(result.fields["eachOccurrenceLimit"].start, 12000)

    def test_conflicting_chunk_values_require_review(self):
        # Duplicate a page of the same submission, then simulate inconsistent model output.
        markdown = self.raw.decode() + "\n" * 13000 + self.raw.decode()
        class InconsistentModel(FixtureModel):
            observed = 0
            def complete_json(inner, **kwargs):
                data = super().complete_json(**kwargs)
                if data["eachOccurrenceLimit"]["value"]:
                    inner.observed += 1
                    if inner.observed > 1:
                        data["eachOccurrenceLimit"]["value"] = "3000000"
                return data
        result = grounded_extract(InconsistentModel(self.expected), markdown, self.raw, "submission-001", self.pipeline.bundle)
        self.assertTrue(any("inconsistent values" in error for error in result.errors))

    def test_nonfinite_model_number_is_blocked(self):
        altered = copy.deepcopy(self.expected)
        altered["eachOccurrenceLimit"]["value"] = "NaN"
        result = grounded_extract(FixtureModel(altered), self.raw.decode(), self.raw, "submission-001", self.pipeline.bundle)
        self.assertTrue(any("invalid decimal" in error for error in result.errors))

    def test_shacl_rejects_wrong_datatype_in_an_otherwise_complete_graph(self):
        result = grounded_extract(self.pipeline.model, self.raw.decode(), self.raw, "submission-001", self.pipeline.bundle)
        _, graph = extraction_facts(SCOPE, self.pipeline.bundle, result)
        predicate = URIRef("https://example.org/insurance/EachOccurrenceLimit")
        subject = next(graph.subjects(predicate, None))
        graph.remove((subject, predicate, None))
        graph.add((subject, predicate, Literal("2000000", datatype=XSD.string)))
        conforms, _ = self.pipeline.bundle.validate_data(graph)
        self.assertFalse(conforms)

    def test_stale_correction_cannot_overwrite_a_newer_review(self):
        original = self.ready()
        a = self.pipeline.stage_correction(self.principal, "insurance", "submission-001", original["run_id"],
                                          "eachOccurrenceLimit", "3000000", QUOTE, "2026-07-01T00:00:00Z")
        b = self.pipeline.stage_correction(self.principal, "insurance", "submission-001", original["run_id"],
                                          "eachOccurrenceLimit", "3000000", QUOTE, "2026-08-01T00:00:00Z")
        self.pipeline.clock = lambda: "2026-11-15T00:00:00Z"
        self.approve(a)
        self.pipeline.clock = lambda: "2026-11-16T00:00:00Z"
        with self.assertRaises(TemporalConflict):
            self.approve(b)
        versions = self.pipeline.store.as_of(SCOPE, valid_at="2026-07-15T00:00:00Z", known_at="2026-11-20T00:00:00Z")
        self.assertEqual(next(f.value["value"] for f in versions if f.slot.predicate.endswith("/EachOccurrenceLimit")), "3000000")

    def test_identity_or_unlinked_feedback_correction_requires_explicit_new_workflow(self):
        original = self.ready()
        with self.assertRaisesRegex(ValueError, "identity"):
            self.pipeline.stage_correction(self.principal, "insurance", "submission-001", original["run_id"],
                                          "policyNumber", "GL-2026-001", "Policy Number: GL-2026-001", "2026-07-01T00:00:00Z")
        with self.assertRaises(FileNotFoundError):
            self.pipeline.stage_correction(self.principal, "insurance", "submission-001", original["run_id"],
                                          "eachOccurrenceLimit", "3000000", QUOTE, "2026-07-01T00:00:00Z", "unknown-feedback")

    def test_correction_cannot_bypass_an_unapproved_initial_extraction(self):
        original = self.stage()
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.pipeline.stage_correction(self.principal, "insurance", "submission-001", original["run_id"],
                "legalName", "Cedar Bridge Manufacturing LLC", "Named Insured: Cedar Bridge Manufacturing LLC", "2026-07-01T00:00:00Z")
        self.assertEqual(self.pipeline.store.history(SCOPE), [])

    def test_fabric_corroboration_reuses_entities_and_preserves_both_sources(self):
        self.ready()
        original_entities = {v.slot.subject for v in self.pipeline.store.history(SCOPE)}
        candidate = self.pipeline.stage_fabric(self.principal, "insurance", "submission-001", self.snapshot, self.bindings)
        self.assertEqual(candidate["status"], "review_required")
        self.assertEqual(len(self.pipeline.store.history(SCOPE)), 13)
        self.pipeline.clock = lambda: "2026-11-02T00:00:00Z"
        self.approve(candidate)
        facts = self.pipeline.store.as_of(SCOPE, valid_at="2026-08-01T00:00:00Z", known_at="2026-11-20T00:00:00Z")
        self.assertEqual({f.slot.subject for f in facts}, original_entities)
        self.assertTrue(all({e.source_kind for e in f.evidence} == {"document", "fabric"} for f in facts))
        # Source-side capture/approval added history; it did not mint duplicate entities.
        self.assertEqual(len(facts), 13)
        answer = asyncio.run(self.runtime.chat.answer(self.principal, request()))
        self.assertEqual({c.source for c in answer.citations}, {"document", "fabric"})
        self.assertEqual(len({c.id for c in answer.citations}), len(answer.citations))

    def test_fabric_wrong_scope_or_unknown_mapping_fails_closed(self):
        bad_scope = self.snapshot | {"tenant_id": "another-tenant"}
        with self.assertRaisesRegex(ValueError, "scope"):
            self.pipeline.attach_fabric(self.principal, "insurance", "submission-001", bad_scope, self.bindings)
        bad_mapping = copy.deepcopy(self.bindings)
        bad_mapping["columns"]["each_occurrence_limit"] = "inventedField"
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.pipeline.attach_fabric(self.principal, "insurance", "submission-001", self.snapshot, bad_mapping)

    def test_feedback_is_review_only_idempotent_and_owner_scoped(self):
        self.ready()
        answer = asyncio.run(self.runtime.chat.answer(self.principal, request()))
        before = [f.to_dict() for f in self.pipeline.store.history(SCOPE)]
        feedback = FeedbackRequest(knowledge_base="insurance", submission_id="submission-001", answer_id=answer.answer_id,
                                   category="wrong_fact", comment="Review the attached endorsement.", proposed_value="3000000", command_id="feedback-one")
        first = self.runtime.chat.feedback(self.principal, feedback)
        self.assertEqual(first["status"], "review_required")
        self.assertEqual(self.runtime.chat.feedback(self.principal, feedback), first)
        self.assertEqual([f.to_dict() for f in self.pipeline.store.history(SCOPE)], before)
        other = self.principal.model_copy(update={"subject_id": "other-reviewer"})
        with self.assertRaises(PermissionError):
            self.runtime.chat.feedback(other, feedback)
        with self.assertRaisesRegex(ValueError, "different (bytes|payload)"):
            self.runtime.chat.feedback(self.principal, feedback.model_copy(update={"proposed_value": "1"}))

    def test_chat_rejects_fabricated_or_missing_model_citations(self):
        self.ready()
        class UngroundedModel:
            def complete_json(inner, **kwargs):
                return {"sentences": [{"text": "The limit is unrelated to the source.", "citation_ids": ["invented-id"]}]}
        self.runtime.chat.model = UngroundedModel()
        with self.assertRaisesRegex(ValueError, "unknown citation"):
            asyncio.run(self.runtime.chat.answer(self.principal, request()))

    def test_external_sources_are_honestly_not_configured_when_unavailable(self):
        self.ready()
        answer = asyncio.run(self.runtime.chat.answer(self.principal, request(include_work_iq=True, include_fabric_iq=True,
                                                                               public_web_query="liability limit definition")))
        statuses = {s.source: s.status for s in answer.sources}
        self.assertEqual(statuses["work_iq"], "not_configured")
        self.assertEqual(statuses["fabric_iq"], "not_configured")
        self.assertEqual(statuses["web_iq"], "not_configured")
        self.assertFalse(any(c.external_live for c in answer.citations))

    def test_live_external_citations_are_not_persisted_and_only_public_query_goes_to_web(self):
        self.ready()
        marker = "REQUEST_ONLY_WORKPLACE_MARKER"
        queries = []
        class Work:
            async def retrieve(inner, query):
                return [{"source_id": "work-item", "text": marker, "locator": "work:permission-trimmed-item"}]
        class Web:
            def search(inner, query):
                queries.append(query)
                return [{"source_id": "public-page", "text": "PUBLIC_WEB_MARKER", "locator": "https://example.org/definition"}]
        answer = asyncio.run(self.runtime.chat.answer(self.principal, request(question="Internal policy GL-2026-001?",
            include_work_iq=True, public_web_query="general liability definition"), work_iq=Work(), web_iq=Web()))
        self.assertEqual(queries, ["general liability definition"])
        self.assertTrue(all(c.external_live for c in answer.citations if c.source in {"work_iq", "web_iq"}))
        persisted = self.pipeline.archive.read(f"{scope_prefix(SCOPE)}/answers/{answer.answer_id}.json").decode()
        self.assertNotIn(marker, persisted)
        self.assertNotIn("PUBLIC_WEB_MARKER", persisted)
        self.assertNotIn("Internal policy", persisted)
        self.assertIn("answer_sha256", persisted)

    def test_external_permission_failure_is_not_leaked_or_treated_as_empty_success(self):
        self.ready()
        class Denied:
            async def retrieve(inner, query):
                raise PermissionError("secret diagnostic detail")
        answer = asyncio.run(self.runtime.chat.answer(self.principal, request(include_work_iq=True), work_iq=Denied()))
        status = next(s for s in answer.sources if s.source == "work_iq")
        self.assertEqual(status.status, "forbidden")
        self.assertNotIn("secret", answer.model_dump_json())

    def test_fabric_snapshot_cannot_be_read_from_another_submission(self):
        self.ready()
        with self.assertRaises(PermissionError):
            asyncio.run(self.runtime.chat.answer(self.principal, request(fabric_snapshot_keys=[
                "tenants/demo-tenant/knowledge/insurance/submissions/another/fabric/snapshot.json"])))

    def test_projection_changes_identity_when_ontology_changes_and_replays_stably(self):
        self.ready()
        old = self.pipeline.project(SCOPE, "2026-08-01T00:00:00Z", "2026-11-20T00:00:00Z")
        self.assertEqual(old, self.pipeline.project(SCOPE, "2026-08-01T00:00:00Z", "2026-11-20T00:00:00Z"))
        profile = self.pipeline.bundle.profile.model_copy(deep=True, update={"version": "1.0.1"})
        self.pipeline.bundle = OntologyBundle(self.pipeline.bundle.ttl, profile)
        new = self.pipeline.project(SCOPE, "2026-08-01T00:00:00Z", "2026-11-20T00:00:00Z")
        self.assertNotEqual(old["history_key"], new["history_key"])


class OntologyTests(unittest.TestCase):
    def test_same_local_name_in_distinct_namespaces_is_not_automatically_merged(self):
        a = '<https://a.example/Policy> a <http://www.w3.org/2002/07/owl#Class> .'
        b = '<https://b.example/Policy> a <http://www.w3.org/2002/07/owl#Class> .'
        result = reconcile_ttl(a, b)
        graph = parse_ttl(result["ttl"])
        self.assertEqual(len(graph), 2)
        self.assertEqual(result["conflicts"], [])
        self.assertNotIn("sameAs", result["ttl"])

    def test_external_imports_are_not_followed(self):
        text = '<urn:ontology> <http://www.w3.org/2002/07/owl#imports> <https://example.org/external.ttl> .'
        with self.assertRaisesRegex(ValueError, "imports"):
            parse_ttl(text)

    def test_same_iri_incompatible_definitions_remain_review_conflicts(self):
        a = '<urn:Policy> <http://www.w3.org/2000/01/rdf-schema#comment> "Insurance agreement" .'
        b = '<urn:Policy> <http://www.w3.org/2000/01/rdf-schema#comment> "Firewall rule" .'
        result = reconcile_ttl(a, b)
        self.assertEqual(len(result["conflicts"]), 1)
        self.assertEqual(len(parse_ttl(result["ttl"])), 2)

    def test_ontology_release_requires_steward_and_is_immutable(self):
        bundle = OntologyBundle.load(PROJECT / "ontology/baseline")
        principal = demo_principal()
        review = ReviewRecord(candidate_sha256=bundle.sha256, decision="approve", rationale="Synthetic ontology stewardship for tests.")
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "v1"
            with self.assertRaises(PermissionError):
                release_bundle(bundle, review, principal.model_copy(update={"roles": frozenset({"Knowledge.Read"})}), "insurance", destination, [])
            release_bundle(bundle, review, principal, "insurance", destination, [])
            self.assertEqual(OntologyBundle.load(destination).sha256, bundle.sha256)
            with self.assertRaises(FileExistsError):
                release_bundle(bundle, review, principal, "insurance", destination, [])


class AuthenticationTests(unittest.TestCase):
    TENANT = "11111111-1111-1111-1111-111111111111"
    OID = "22222222-2222-2222-2222-222222222222"
    AUDIENCE = "api://ontology-fusion"

    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def verifier(self, grants=None):
        jwks = SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=self.key.public_key()))
        return EntraVerifier(self.TENANT, self.AUDIENCE, grants if grants is not None else {self.OID: ["insurance"]}, jwks)

    def token(self, *, key=None, **updates):
        now = int(time.time())
        claims = dict(tid=self.TENANT, oid=self.OID, aud=self.AUDIENCE,
                      iss=f"https://login.microsoftonline.com/{self.TENANT}/v2.0", exp=now+300, iat=now-1, nbf=now-1,
                      roles=["Knowledge.Read"], scp="Knowledge.Read")
        return jwt.encode(claims | updates, key or self.key, algorithm="RS256")

    def test_signature_tenant_audience_expiry_and_claim_shape_are_enforced(self):
        verifier = self.verifier()
        self.assertEqual(verifier.verify(self.token()).subject_id, self.OID)
        invalid_tokens = [self.token(key=self.other_key), self.token(tid="33333333-3333-3333-3333-333333333333"),
                          self.token(aud="another-api"), self.token(exp=int(time.time())-3600),
                          self.token(roles="Knowledge.Read"), self.token(roles=[42]), self.token(oid={"bad": "shape"})]
        for token in invalid_tokens:
            with self.subTest(token_kind=invalid_tokens.index(token)):
                with self.assertRaises(PermissionError):
                    verifier.verify(token)

    def test_api_requires_bearer_and_knowledge_access_even_for_signed_tokens(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = create_runtime(PROJECT, Path(directory))
            runtime.local = False  # Keep local dependencies; exercise real Entra verifier middleware.
            try:
                with TestClient(create_app(runtime, verifier=self.verifier())) as client:
                    self.assertEqual(client.get("/ontology/insurance").status_code, 401)
                    self.assertEqual(client.get("/ontology/insurance", headers={"Authorization": "Bearer " + self.token(key=self.other_key)}).status_code, 403)
                    self.assertEqual(client.get("/ontology/insurance", headers={"Authorization": "Bearer " + self.token()}).status_code, 200)
                    self.assertEqual(client.get("/ontology/other-kb", headers={"Authorization": "Bearer " + self.token()}).status_code, 403)
                    self.assertEqual(client.get("/ontology/insurance", headers={"Authorization": "Bearer " + self.token(roles=[])}).status_code, 403)
            finally:
                runtime.pipeline.store.close()


if __name__ == "__main__":
    unittest.main()
