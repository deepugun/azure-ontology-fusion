"""Real MCP SDK client/server protocol over in-memory transport, no cloud calls."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.mcp_server import build_server, EntraMCPVerifier
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope
import test_application as application_tests
from test_application import PROJECT, SAMPLE, request


def payload(result):
    if result.isError:
        raise AssertionError(result.content)
    if result.structuredContent:
        return result.structuredContent
    return json.loads(next(content.text for content in result.content if content.type == "text"))


class MCPProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = create_runtime(PROJECT, Path(self.temp.name))
        pipeline = self.runtime.pipeline
        pipeline.clock = lambda: "2026-11-01T00:00:00Z"
        candidate = pipeline.stage(demo_principal(), "insurance", "submission-001", "submission-001",
                                   (SAMPLE / "submission.md").read_bytes(), "text/markdown")
        pipeline.approve(demo_principal(), "insurance", "submission-001", candidate["run_id"], ReviewRecord(
            candidate_sha256=candidate["candidate_sha256"], decision="approve", rationale="One submission approval for protocol test."))
        self.server = build_server(self.runtime)

    def tearDown(self):
        self.runtime.pipeline.store.close()
        self.temp.cleanup()

    async def test_tools_list_and_calls_retrieve_the_same_ontology_and_temporal_store(self):
        async with create_connected_server_and_client_session(self.server) as client:
            listing = await client.list_tools()
            self.assertEqual({t.name for t in listing.tools}, {"get_ontology", "query_facts", "ask_knowledge", "submit_feedback"})
            ontology = payload(await client.call_tool("get_ontology", {"knowledge_base": "insurance"}))
            self.assertEqual(ontology["sha256"], self.runtime.pipeline.bundle.sha256)
            result = payload(await client.call_tool("query_facts", {
                "knowledge_base": "insurance", "submission_id": "submission-001",
                "valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-10T00:00:00Z"}))
            self.assertEqual(len(result["facts"]), 13)
            limit = next(f for f in result["facts"] if f["slot"]["predicate"].endswith("/EachOccurrenceLimit"))
            self.assertEqual(limit["value"]["value"], "2000000")
            empty = payload(await client.call_tool("query_facts", {
                "knowledge_base": "insurance", "submission_id": "submission-001",
                "valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-10-01T00:00:00Z"}))
            self.assertEqual(empty["facts"], [])

    async def test_chat_feedback_round_trip_does_not_mutate_canonical_facts(self):
        scope = Scope("demo-tenant", "insurance", "submission-001")
        before = [f.to_dict() for f in self.runtime.pipeline.store.history(scope)]
        async with create_connected_server_and_client_session(self.server) as client:
            answer = payload(await client.call_tool("ask_knowledge", {"request": request(include_work_iq=True).model_dump()}))
            self.assertEqual(answer["ontology_sha256"], self.runtime.pipeline.bundle.sha256)
            self.assertTrue(answer["citations"])
            self.assertEqual(next(s["status"] for s in answer["sources"] if s["source"] == "work_iq"), "not_configured")
            feedback_args = {"request": {
                "knowledge_base": "insurance", "submission_id": "submission-001", "answer_id": answer["answer_id"],
                "category": "wrong_fact", "comment": "Review the endorsement on this same submission.",
                "proposed_value": "3000000", "command_id": "mcp-feedback-one"}}
            feedback = payload(await client.call_tool("submit_feedback", feedback_args))
            replay = payload(await client.call_tool("submit_feedback", feedback_args))
            self.assertEqual(feedback, replay)
            self.assertEqual(feedback["status"], "review_required")
        self.assertEqual([f.to_dict() for f in self.runtime.pipeline.store.history(scope)], before)

    async def test_unknown_knowledge_base_and_invalid_time_are_tool_errors(self):
        async with create_connected_server_and_client_session(self.server) as client:
            forbidden = await client.call_tool("get_ontology", {"knowledge_base": "ungranted"})
            self.assertTrue(forbidden.isError)
            invalid = await client.call_tool("query_facts", {"knowledge_base": "insurance", "submission_id": "submission-001",
                                                           "valid_at": "not-a-date", "known_at": "2026-11-20T00:00:00Z"})
            self.assertTrue(invalid.isError)

    def test_unauthenticated_local_server_cannot_bind_public_interfaces(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            build_server(self.runtime, host="0.0.0.0")

    async def test_live_tools_reject_missing_authenticated_context(self):
        auth = application_tests.AuthenticationTests()
        application_tests.AuthenticationTests.setUpClass()
        self.runtime.local = False
        with patch.dict(os.environ, {"FUSION_MCP_RESOURCE_URL": "https://fusion.example.org/mcp"}):
            server = build_server(self.runtime, verifier=auth.verifier())
            # In-memory transport deliberately supplies no HTTP auth middleware
            # context. Tools must still reject it, even though listing is possible.
            async with create_connected_server_and_client_session(server) as client:
                result = await client.call_tool("get_ontology", {"knowledge_base": "insurance"})
                self.assertTrue(result.isError)

    async def test_mcp_token_verifier_returns_scopes_only_after_real_jwt_validation(self):
        auth = application_tests.AuthenticationTests()
        application_tests.AuthenticationTests.setUpClass()
        verifier = EntraMCPVerifier(auth.verifier())
        valid = await verifier.verify_token(auth.token())
        self.assertEqual(valid.subject, auth.OID)
        self.assertEqual(valid.scopes, ["Knowledge.Read"])
        self.assertIsNone(await verifier.verify_token(auth.token(key=auth.other_key)))
        for malformed in (None, ["Knowledge.Read"], 42):
            self.assertIsNone(await verifier.verify_token(auth.token(scp=malformed)))


if __name__ == "__main__":
    unittest.main()
