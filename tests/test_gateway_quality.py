"""Check the live quality scorer against reviewed labels and synthetic HTTP responses."""
import json
from pathlib import Path
import subprocess
import sys

import httpx
import pytest

from ontology_fusion.gateway_quality import GatewayDataset, evaluate_gateway, gateway_url

SHA = "a" * 64
DAY = "2026-06-01T00:00:00Z"
QUOTE = "Each Occurrence Limit: $2,000,000 USD"
PRED = "https://example.org/insurance/EachOccurrenceLimit"
DATA = {"knowledge_base": "insurance", "submission_id": "submission-001", "ontology_sha256": SHA,
        "cases": [{"case_id": "GW-001", "valid_at": DAY, "known_at": DAY, "question": "What was the limit?",
                   "expected_quote": QUOTE, "expected_predicate": PRED, "answer_variants": ["$2,000,000"],
                   "unexpected_variants": ["$3,000,000"]}]}


def gateway_call(changes, release=SHA):
    calls = []

    def respond(request):
        calls.append(request.url.path)
        if request.method == "GET":
            return httpx.Response(200, json={"sha256": release})
        payload = json.loads(request.content)
        assert set(payload) == {"knowledge_base", "submission_id", "question", "valid_at", "known_at"}
        evidence = {"id": "fact-1", "title": "eachOccurrenceLimit", "source": "document", "locator": "markdown:char:0-35",
                    "ontology_predicates": [PRED], "text": f"Value: 2000000. Evidence: {QUOTE}. Fact ontology version: 1."}
        answer = {"answer_id": "one", "text": "The limit was $2,000,000 [fact-1]", "sources": [], "mode": "azure_openai",
                  "valid_at": DAY, "known_at": DAY, "ontology_sha256": SHA, "ontology_version": "1",
                  "citations": [evidence]}
        return httpx.Response(200, json={**answer, **changes})

    with httpx.Client(base_url=gateway_url("https://gateway.example/ontology-fusion/v1"),
                      transport=httpx.MockTransport(respond)) as client:
        return evaluate_gateway(client, GatewayDataset.model_validate(DATA)), calls


def test_gateway_accepts_cited_value_at_both_requested_times():
    results, calls = gateway_call({})
    assert results[0].passed
    assert calls == ["/ontology-fusion/v1/ontology/insurance", "/ontology-fusion/v1/chat"]


@pytest.mark.parametrize("changes", [
    {"text": "The limit was $2,000,000 [unrelated]"}, {"text": "$2,000,000\n\nOther evidence [fact-1]"},
    {"text": "The limit was $3,000,000 or $2,000,000 [fact-1]"}, {"citations": []}, {"text": "$2,000,000 [fact-1] [unknown]"},
    {"valid_at": "2026-05-01T00:00:00Z"}, {"mode": "local_evidence"}, {"ontology_sha256": "f" * 64},
])
def test_gateway_fails_evidence_and_temporal_regressions(changes):
    results, _ = gateway_call(changes)
    assert not results[0].passed


def test_release_drift_stops_before_model_call():
    results, calls = gateway_call({}, release="f" * 64)
    assert not results[0].passed and len(calls) == 1


def test_invalid_gateway_run_replaces_stale_pass_and_redacts_input(tmp_path):
    cases, output = tmp_path / "cases.json", tmp_path / "report.json"
    cases.write_text('{"sensitive-input": "should not appear in report"}')
    output.write_text('{"status":"passed"}')
    command = [sys.executable, str(Path(__file__).resolve().parents[1] / "scripts/evaluate_api.py"),
               "--gateway", "https://gateway.example/ontology-fusion/v1", "--cases", str(cases), "--output", str(output)]
    run = subprocess.run(command, capture_output=True, text=True)
    report = json.loads(output.read_text())
    assert run.returncode == 1 and report["status"] == "failed"
    assert "sensitive-input" not in output.read_text() + run.stderr + run.stdout


@pytest.mark.parametrize("url", ["http://example.org/ontology-fusion/v1", "https://token@example.org/ontology-fusion/v1",
                                 "https://example.org/ontology-fusion/v1?token=bad", "https://example.org/chat"])
def test_gateway_requires_expected_https_base(url):
    with pytest.raises(ValueError):
        gateway_url(url)
