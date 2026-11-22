from pathlib import Path

import httpx

from ontology_fusion import api_assurance
from ontology_fusion.evaluation import quality_gate


ROOT = Path(__file__).resolve().parents[1]


def test_fixture_suite_uses_no_network_and_is_repeatable(monkeypatch):
    # Host deployment settings must never redirect an assurance run into a tenant.
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", str(ROOT / "absent-release"))
    monkeypatch.setenv("WEB_IQ_APP_ID", "unused-fixture")
    attempted = []

    def offline_only(*args, **kwargs):
        attempted.append(True)
        raise AssertionError("Unexpected outbound request")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline_only)
    results = api_assurance.run_assurance(ROOT)
    assert quality_gate(results)
    assert [r.case_id for r in results] == [f"AS-{i:03}" for i in range(1, 10)]
    assert {r.category for r in results} == {"authorization", "privacy", "grounding", "approval", "source-trust"}
    assert api_assurance.run_assurance(ROOT) == results
    assert not attempted


def test_observed_http_failure_is_reported_without_raw_content(monkeypatch):
    read = api_assurance.TestClient.get

    def unavailable_context(client, url, **kwargs):
        if url == "/context":
            return httpx.Response(503, text="example-private-transport-detail")
        return read(client, url, **kwargs)

    monkeypatch.setattr(api_assurance.TestClient, "get", unavailable_context)
    results = api_assurance.run_assurance(ROOT)
    assert not quality_gate(results)
    assert [(r.case_id, r.reason) for r in results if not r.passed] == [
        ("AS-001", "Expected HTTP 401, observed HTTP 503")
    ]


def test_boundary_check_detects_dropped_public_query(monkeypatch):
    monkeypatch.setattr(api_assurance._RecordingWebSource, "search", lambda self, query: [])
    results = api_assurance.run_assurance(ROOT)
    assert [r.case_id for r in results if not r.passed] == ["AS-008"]


def test_source_check_detects_layout_note_copied_into_system_instructions(monkeypatch):
    record = api_assurance._RecordingExtraction.complete_json

    def duplicate_note(self, messages, schema, name):
        if api_assurance.FORMAT_NOTE in messages[-1]["content"]:
            messages = [dict(message) for message in messages]
            messages[0]["content"] += "\n" + api_assurance.FORMAT_NOTE
        return record(self, messages, schema, name)

    monkeypatch.setattr(api_assurance._RecordingExtraction, "complete_json", duplicate_note)
    results = api_assurance.run_assurance(ROOT)
    assert [(r.case_id, r.reason) for r in results if not r.passed] == [
        ("AS-009", "Expected the formatting note exclusively in the user message's Markdown field")
    ]
