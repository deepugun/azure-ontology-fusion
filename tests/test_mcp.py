"""Real MCP SDK client/server protocol over in-memory transport, no cloud calls."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient

from mcp.shared.memory import create_connected_server_and_client_session

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.mcp_server import build_server, EntraMCPVerifier
from ontology_fusion.postgres_graph import StaleProjection
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope
import test_application as application_tests
from test_application import PROJECT, SAMPLE, request


CORE_READS = {"get_ontology", "query_facts", "search_approved_evidence", "assess_published_gl_guideline"}


def payload(result):
    if result.isError:
        raise AssertionError(result.content)
    if result.structuredContent:
        return result.structuredContent
    return json.loads(next(content.text for content in result.content if content.type == "text"))


class MCPProtocolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("FUSION_MCP_ACCESS", None)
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
            self.assertEqual({t.name for t in listing.tools}, CORE_READS | {"ask_knowledge", "submit_feedback"})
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

    def test_mcp_access_rejects_unknown_or_empty_configuration(self):
        for value in ("", "readonly", "READ-ONLY"):
            with self.subTest(value=value), patch.dict(os.environ, {"FUSION_MCP_ACCESS": value}):
                with self.assertRaisesRegex(ValueError, "FUSION_MCP_ACCESS"):
                    build_server(self.runtime)

    async def test_read_only_local_profile_exposes_all_scoped_read_tools(self):
        with patch.dict(os.environ, {"FUSION_MCP_ACCESS": "read-only"}):
            server = build_server(self.runtime)
        async with create_connected_server_and_client_session(server) as client:
            listing = await client.list_tools()
            self.assertEqual({t.name for t in listing.tools}, CORE_READS)
            self.assertTrue(all(t.annotations.readOnlyHint for t in listing.tools))
            result = payload(await client.call_tool("query_facts", {
                "knowledge_base": "insurance", "submission_id": "submission-001",
                "valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-10T00:00:00Z"}))
            self.assertEqual(len(result["facts"]), 13)

    async def test_read_only_search_and_pinned_guideline_match_rest_without_side_effects(self):
        with patch.dict(os.environ, {"FUSION_MCP_ACCESS": "read-only"}):
            server = build_server(self.runtime)
        args = {"knowledge_base": "insurance", "submission_id": "submission-001"}
        times = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}
        scope = Scope("demo-tenant", "insurance", "submission-001")
        pipe = self.runtime.pipeline
        root = next(f.slot.subject for f in pipe.store.history(scope) if f.slot.predicate.endswith("/PolicyNumber"))
        search = {"query": "each occurrence limit", "root_subject": root, "limit": 1, **times}
        base = "/knowledge/insurance/submissions/submission-001"
        catalog = "/knowledge/insurance/guidelines/gl-minimum-limit"
        definition = {"policy_reference": "synthetic-threshold-for-MCP-test", "policy_version": "v1",
                      "minimum_usd": "2500000.00", "valid_from": "2026-07-01T00:00:00Z"}
        with TestClient(create_app(self.runtime)) as rest:
            draft = rest.post(catalog + "/preview", json=definition)
            draft.raise_for_status()
            release = rest.post(catalog + "/releases", json={
                "definition": definition, "expected_definition_sha256": draft.json()["definition_sha256"],
                "rationale": "Reviewed synthetic threshold for this protocol comparison."})
            release.raise_for_status()
            pin = release.json()["guideline_sha256"]
            expected_search = rest.post(base + "/evidence/search", json=search)
            expected_assessment = rest.post(base + "/assessments/gl-guidelines/" + pin, json=times)
            expected_search.raise_for_status()
            expected_assessment.raise_for_status()
        async with create_connected_server_and_client_session(server) as client:
            with (patch.object(pipe.archive, "put_immutable") as archive_write,
                  patch.object(pipe.store, "commit_many") as commit,
                  patch.object(self.runtime, "iq_clients") as iq, patch.object(pipe, "model") as model):
                found = payload(await client.call_tool("search_approved_evidence", args | {"request": search}))
                self.assertEqual(found, expected_search.json())
                self.assertEqual(len(found["hits"]), 1)
                self.assertEqual(found["hits"][0]["via_relationship"]["slot"]["subject"], root)
                assessment = payload(await client.call_tool("assess_published_gl_guideline", args | {
                    "guideline_sha256": pin, "times": times}))
                self.assertEqual(assessment, expected_assessment.json())
                self.assertEqual(assessment["rule"]["guideline_sha256"], pin)
                self.assertEqual((assessment["outcome"], assessment["observed_usd"]), ("below_minimum", "2000000.00"))
                for bad_input in ({"limit": 11}, {"query": "!"}, {"root_subject": "invalid"}):
                    result = await client.call_tool("search_approved_evidence", args | {"request": search | bad_input})
                    self.assertTrue(result.isError)
                for invalid_pin in ("0" * 64, "../invalid"):
                    result = await client.call_tool("assess_published_gl_guideline", args | {
                        "guideline_sha256": invalid_pin, "times": times})
                    self.assertTrue(result.isError)
                earlier = times | {"known_at": "2026-10-01T00:00:00Z"}
                result = await client.call_tool("assess_published_gl_guideline", args | {
                    "guideline_sha256": pin, "times": earlier})
                self.assertTrue(result.isError)
                with patch.object(pipe.store, "as_of_predicates", side_effect=RuntimeError("private DB detail")):
                    result = await client.call_tool("search_approved_evidence", args | {"request": search})
                    self.assertTrue(result.isError)
                    self.assertNotIn("private DB detail", result.content[0].text)
                archive_write.assert_not_called()
                commit.assert_not_called()
                iq.assert_not_called()
                self.assertEqual(model.mock_calls, [])

    async def test_read_only_http_registers_only_scoped_reads_and_rejects_unlisted_calls(self):
        auth = application_tests.AuthenticationTests()
        auth.setUpClass()
        self.runtime.local = False
        self.runtime.postgres_connection_factory = Mock()
        self.runtime.release_knowledge_base = "insurance"
        verifier = auth.verifier({auth.OID: ["insurance", "another"]})
        with patch.dict(os.environ, {"FUSION_MCP_ACCESS": "read-only",
                                    "FUSION_MCP_RESOURCE_URL": "https://fusion.example.org/mcp"}):
            app = build_server(self.runtime, host="0.0.0.0", verifier=verifier).streamable_http_app()
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://backend.internal",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client:
            listing = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
            self.assertEqual((await client.post("/mcp", json=listing)).status_code, 401)
            client.headers["Authorization"] = "Bearer " + auth.token()
            tools = (await client.post("/mcp", json=listing)).json()["result"]["tools"]
            self.assertEqual({t["name"] for t in tools},
                             CORE_READS | {"graph_snapshot", "graph_neighbors"})
            self.assertTrue(all(t["annotations"]["readOnlyHint"] for t in tools))

            async def call(name, arguments):
                response = await client.post("/mcp", json={
                    "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                    "params": {"name": name, "arguments": arguments}})
                response.raise_for_status()
                return response.json()["result"]

            args = {"knowledge_base": "insurance"}
            self.assertFalse((await call("get_ontology", args))["isError"])
            self.assertTrue((await call("get_ontology", {"knowledge_base": "another"}))["isError"])
            times = {"valid_at": "2026-09-01T00:00:00Z", "known_at": "2026-11-10T00:00:00Z"}
            with patch.object(self.runtime.pipeline.store, "as_of", return_value=[]) as read:
                self.assertFalse((await call("query_facts", {**args, "submission_id": "s1", **times}))["isError"])
                read.assert_called_once_with(Scope(auth.TENANT, "insurance", "s1"), **times)
            with patch.object(self.runtime, "chat") as chat, patch.object(self.runtime, "iq_clients") as iq:
                omitted = {"ask_knowledge": request().model_dump(), "submit_feedback": {
                    "knowledge_base": "insurance", "submission_id": "s1", "answer_id": "a1",
                    "category": "wrong_fact", "comment": "Review the cited amount.", "command_id": "cmd1"}}
                for name, body in omitted.items():
                    result = await call(name, {"request": body})
                    self.assertTrue(result["isError"])
                    self.assertIn("Unknown tool", result["content"][0]["text"])
                self.assertEqual(chat.mock_calls, [])
                iq.assert_not_called()
            client.headers["Authorization"] = "Bearer " + auth.token(roles=[])
            self.assertTrue((await call("get_ontology", args))["isError"])

    async def test_http_discovery_uses_the_gateway_resource_and_entra_issuer(self):
        auth = application_tests.AuthenticationTests()
        auth.setUpClass()
        verifier = auth.verifier()
        self.runtime.local = False
        resource = "https://gateway.example.org/ontology-fusion/mcp"
        metadata = "/.well-known/oauth-protected-resource/ontology-fusion/mcp"
        with patch.dict(os.environ, {"FUSION_MCP_RESOURCE_URL": resource}):
            app = build_server(self.runtime, host="0.0.0.0", verifier=verifier).streamable_http_app()

        initialize = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "test-client", "version": "1"}},
        }
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://backend.internal",
            headers={"Accept": "application/json, text/event-stream"},
        ) as client:
            challenge = await client.post("/mcp", json=initialize)
            self.assertEqual(challenge.status_code, 401)
            self.assertIn('resource_metadata="https://gateway.example.org' + metadata + '"',
                          challenge.headers["www-authenticate"])
            response = await client.get(metadata)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["resource"], resource)
            self.assertEqual(response.json()["authorization_servers"], [verifier.issuer])
            authorized = await client.post("/mcp", json=initialize,
                                           headers={"Authorization": "Bearer " + auth.token()})
            self.assertEqual(authorized.status_code, 200)
            self.assertEqual(authorized.json()["result"]["serverInfo"]["name"], "Azure Ontology Fusion")

    def test_public_resource_url_rejects_ambiguous_discovery_locations(self):
        self.runtime.local = False
        for url in ("http://gateway.example/mcp", "https:///mcp", "https://user@gateway.example/mcp",
                    "https://gateway.example/mcp?key=value", "https://gateway.example/mcp#discovery"):
            with self.subTest(url=url), patch.dict(os.environ, {"FUSION_MCP_RESOURCE_URL": url}):
                with self.assertRaisesRegex(ValueError, "FUSION_MCP_RESOURCE_URL"):
                    build_server(self.runtime, verifier=Mock())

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

    async def test_live_graph_tools_bind_verified_scope_and_use_fresh_bounded_reads(self):
        auth = application_tests.AuthenticationTests()
        auth.setUpClass()
        verifier = auth.verifier({auth.OID: ["insurance", "other"]})
        self.runtime.release_knowledge_base = "insurance"
        reader = await EntraMCPVerifier(verifier).verify_token(auth.token())
        self.runtime.local = False
        self.runtime.postgres_connection_factory = Mock()
        with patch.dict(os.environ, {"FUSION_MCP_RESOURCE_URL": "https://fusion.example.org/mcp"}):
            server = build_server(self.runtime, verifier=verifier)
        scope = Scope(auth.TENANT, "insurance", "submission-001")
        times = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}
        args = {"knowledge_base": "insurance", "submission_id": scope.submission_id, **times}
        seed = {"start_iri": "urn:policy:1", "predicates": ["urn:relationship:insured"]}
        with patch.object(self.runtime, "graph_projector") as factory:
            projector = factory.return_value
            projector.snapshot.return_value = {"generation_id": "gen1", "assertions": []}
            projector.neighbors.return_value = {"generation_id": "gen1", "edges": [], "nodes": []}
            async with create_connected_server_and_client_session(server) as client:
                tools = {tool.name: tool for tool in (await client.list_tools()).tools}
                for name in ("graph_snapshot", "graph_neighbors"):
                    self.assertTrue(tools[name].annotations.readOnlyHint)
                    self.assertNotIn("allow_stale", tools[name].inputSchema["properties"])
                self.assertTrue((await client.call_tool("graph_neighbors", args | seed)).isError)
                with patch("ontology_fusion.mcp_server.get_access_token", return_value=reader):
                    denied = await client.call_tool("graph_snapshot", args | {"knowledge_base": "other"})
                    self.assertTrue(denied.isError)
                    invalid = await client.call_tool("graph_neighbors", args | seed | {"max_depth": 4})
                    self.assertTrue(invalid.isError)
                    factory.assert_not_called()

                    snapshot = payload(await client.call_tool("graph_snapshot", args | {"subject": "urn:party:1"}))
                    self.assertEqual(snapshot, projector.snapshot.return_value)
                    factory.assert_called_with(scope)
                    projector.snapshot.assert_called_once_with(scope, **times, subject="urn:party:1", limit=500)

                    neighbors = payload(await client.call_tool("graph_neighbors", args | seed | {"max_depth": 1}))
                    self.assertEqual(neighbors, projector.neighbors.return_value)
                    factory.assert_called_with(scope)
                    projector.neighbors.assert_called_once_with(
                        scope, **times, **seed, max_depth=1, max_nodes=200, max_edges=500,
                    )
                    projector.snapshot.side_effect = StaleProjection("Active graph is stale")
                    stale = await client.call_tool("graph_snapshot", args)
                    self.assertTrue(stale.isError)
                    self.assertIn("stale", stale.content[0].text)
                    projector.snapshot.side_effect = RuntimeError("private-db-host: connection failed")
                    unavailable = await client.call_tool("graph_snapshot", args)
                    self.assertTrue(unavailable.isError)
                    self.assertIn("unavailable", unavailable.content[0].text)
                    self.assertNotIn("private-db-host", unavailable.content[0].text)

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
