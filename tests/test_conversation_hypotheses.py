"""Ephemeral answer graphs distinguish cited evidence from the caller's hypotheses."""
import json
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.runtime import create_runtime

PROJECT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
PATH = BASE + "/conversation/hypotheses"
TIMES = {"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-05T00:00:00Z"}


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", str(PROJECT / "ontology/baseline"))
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", "0")
    monkeypatch.delenv("FUSION_DOCUMENT_ACCESS_FILE", raising=False)
    runtime = create_runtime(PROJECT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    runtime.pipeline.clock = lambda: "2026-11-01T00:00:00Z"
    auth = Mock()
    auth.verify.return_value = demo_principal()
    with TestClient(create_app(runtime, auth), headers={"Authorization": "Bearer fixture"}) as client:
        candidate = client.put(BASE + "/documents/submission-001", content=(PROJECT / "examples/submission/submission.md").read_bytes(),
                               headers={"Content-Type": "text/markdown"}).json()
        client.post(BASE + "/reviews/" + candidate["run_id"], json={"decision": "approve",
                    "candidate_sha256": candidate["candidate_sha256"], "rationale": "Checked the original source document."}).raise_for_status()
        yield client, runtime, auth
    runtime.pipeline.store.close()


def chat(client, **extra):
    response = client.post("/chat", json={**TIMES, "knowledge_base": "insurance", "submission_id": "submission-001",
                                         "question": "Compare the occurrence and aggregate limits.", **extra})
    response.raise_for_status()
    return response.json()


def edge(left, right, rel="may_relate"):
    return {"source": {"answer_id": left[0], "citation_id": left[1]}, "relationship": rel,
            "target": {"answer_id": right[0], "citation_id": right[1]}}


def ref(answer, index=0):
    return answer["answer_id"], answer["citations"][index]["id"]


def test_scoped_read_only_graph_keeps_answer_specific_citations_distinct(session):
    client, runtime, _ = session
    a, b = chat(client), chat(client)
    assert ref(a)[1] == ref(b)[1]
    edges = [edge(ref(a), ref(b), "may_relate"), edge(ref(a, 1), ref(b), "may_support")]
    archive, store = runtime.pipeline.archive, runtime.pipeline.store
    with (patch.object(archive, "put_immutable", side_effect=AssertionError("Unexpected archive write")),
          patch.object(store, "as_of", side_effect=AssertionError("Unexpected fact lookup")),
          patch.object(store, "commit_many", side_effect=AssertionError("Unexpected fact commit"))):
        response = client.post(PATH, json={"hypotheses": edges})
        response.raise_for_status()
        result = response.json()
        assert client.post(PATH, json={"hypotheses": list(reversed(edges))}).json() == result
    assert (result["valid_at"], result["known_at"], result["ontology_sha256"]) == (a["valid_at"], a["known_at"], a["ontology_sha256"])
    assert {n["answer_id"] for n in result["answers"]} == {a["answer_id"], b["answer_id"]}
    same_ref = [n["node_id"] for n in result["citations"] if n["citation_id"] == ref(a)[1]]
    assert len(set(same_ref)) == 2
    assert len(result["verified_citation_links"]) == 3 and len(result["hypotheses"]) == 2
    nodes = {c["node_id"] for c in result["citations"]}
    assert all(n["source_node_id"] in nodes and n["target_node_id"] in nodes for n in result["hypotheses"])
    assert all(n["citation_node_id"] in nodes for n in result["verified_citation_links"])
    assert "Cedar Bridge" not in response.text and "markdown:char:" not in response.text


def test_only_actually_cited_ids_and_no_external_content(session):
    client, runtime, _ = session
    class Work:
        async def retrieve(self, query):
            return [{"source_id": "private-resource", "locator": "private-locator", "title": "private-title",
                     "text": "Marker-Private-Work-Content"}]

    class Model:
        def complete_json(self, *, messages, schema, name):
            evidence = json.loads(messages[-1]["content"])["evidence"]
            picked = [next(x["id"] for x in evidence if x["source"] == source) for source in ("document", "work_iq")]
            return {"sentences": [{"text": "A synthetic finding.", "citation_ids": picked}]}

    runtime.chat.model = Model()
    with patch.object(runtime, "iq_clients", return_value={"work_iq": Work()}):
        answer = chat(client, include_work_iq=True)
    document = next(c for c in answer["citations"] if c["source"] == "document" and c["id"] in answer["text"])
    external = next(c for c in answer["citations"] if c["source"] == "work_iq")
    unused = next(c for c in answer["citations"] if c["id"] not in answer["text"])
    aid = answer["answer_id"]
    response = client.post(PATH, json={"hypotheses": [edge((aid, external["id"]), (aid, document["id"]))]})
    response.raise_for_status()
    assert any(node["source"] == "work_iq" and node["external_live"] for node in response.json()["citations"])
    archived = next(runtime.pipeline.archive.root.rglob("answers/" + aid + ".json")).read_text()
    for marker in ("private-resource", "private-locator", "private-title", "Marker-Private-Work-Content", "A synthetic finding."):
        assert marker not in response.text and marker not in archived
    result = client.post(PATH, json={"hypotheses": [edge((aid, unused["id"]), (aid, document["id"]))]})
    assert result.status_code == 422


def test_wrong_answer_owner_scope_or_revoked_grant(session, tmp_path, monkeypatch):
    client, _, auth = session
    a = chat(client)
    body = {"hypotheses": [edge(ref(a), ref(a, 1))]}
    assert client.post(PATH, json=body).status_code == 200
    for principal, code in (
        (demo_principal().model_copy(update={"subject_id": "another-reader"}), 404),
        (demo_principal().model_copy(update={"tenant_id": "another-tenant"}), 404),
        (demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Ingest"})}), 403),
    ):
        auth.verify.return_value = principal
        assert client.post(PATH, json=body).status_code == code
    auth.verify.return_value = demo_principal()
    assert client.post(PATH, headers={"Authorization": ""}, json=body).status_code == 401
    assert client.post(PATH.replace("submission-001", "another"), json=body).status_code == 404
    assert client.post(PATH.replace("insurance", "another"), json=body).status_code == 403
    rules = tmp_path / "visibility.json"
    rules.write_text(json.dumps({"version": 1, "submissions": []}), encoding="utf-8")
    monkeypatch.setenv("FUSION_DOCUMENT_ACCESS_FILE", str(rules))
    assert client.post(PATH, json=body).status_code == 403


def test_release_clocks_and_archive_integrity(session):
    client, runtime, _ = session
    a = chat(client)
    for different in ({"valid_at": "2026-07-01T00:00:00Z"}, {"known_at": "2026-11-06T00:00:00Z"}):
        assert client.post(PATH, json={"hypotheses": [edge(ref(a), ref(chat(client, **different)))]}).status_code == 409
    old_bundle = runtime.chat.bundle
    runtime.chat.bundle = OntologyBundle(old_bundle.ttl, old_bundle.profile.model_copy(update={"version": "another-release"}))
    b = chat(client)
    assert client.post(PATH, json={"hypotheses": [edge(ref(a), ref(b))]}).status_code == 409
    key = next(runtime.pipeline.archive.root.rglob("answers/" + a["answer_id"] + ".json"))
    record = json.loads(key.read_text())
    body = {"hypotheses": [edge(ref(a), ref(a, 1))]}
    key.write_text(json.dumps({**record, "cited_sources": {}}), encoding="utf-8")
    assert client.post(PATH, json=body).status_code == 409
    for legacy in ("metadata_sha256", "cited_sources"):
        del record[legacy]
    key.write_text(json.dumps(record), encoding="utf-8")
    assert client.post(PATH, json=body).status_code == 409


def test_limits_and_invalid_hypotheses(session):
    client, runtime, _ = session
    a = chat(client)
    same = edge(ref(a), ref(a))
    valid = edge(ref(a), ref(a, 1))
    for edges in ([same], [valid, valid], [valid] * 17, [],
                  [edge(ref(a), (a["answer_id"], "missing-citation"))],
                  [edge(ref(a), ref(a, 1), "approved")]):
        assert client.post(PATH, json={"hypotheses": edges}).status_code == 422
    with patch.object(runtime.pipeline.archive, "read", side_effect=AssertionError("Budget must precede lookup")):
        edges = [edge((str(uuid4()), "fact-a"), (str(uuid4()), "fact-b")) for _ in range(3)]
        assert client.post(PATH, json={"hypotheses": edges}).status_code == 422
