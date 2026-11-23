import json
import os
from pathlib import Path

from ontology_fusion.api_evals import AFTER, AUGUST, _score_answer, run_chat_evals
from ontology_fusion.contracts import ChatAnswer
from ontology_fusion.evaluation import quality_gate

ROOT = Path(__file__).resolve().parents[1]


def test_chat_api_eval_cases_pass_in_a_fresh_http_rehearsal(monkeypatch, tmp_path):
    configured_dir = str(tmp_path / "deployed-release")
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", configured_dir)
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", "deployment-value")
    results = run_chat_evals(ROOT)
    assert os.environ["FUSION_ONTOLOGY_DIR"] == configured_dir
    assert os.environ["FUSION_RECOVERY_PASSES"] == "deployment-value"
    assert quality_gate(results), [(r.case_id, r.reason) for r in results if not r.passed]
    assert len({r.case_id for r in results}) == len(results)
    assert {r.category for r in results} >= {
        "time-and-release", "temporal-answer", "retrieval", "source-spans", "source-separation",
        "abstention", "source-status", "synthesis", "citation-integrity",
    }


def test_quality_checks_detect_corrupted_span_amount_unknown_citation_and_wrong_clock():
    sample = ROOT / "examples/submission"
    answer = ChatAnswer.model_validate_json((ROOT / "examples/generated/chat-after.json").read_text())
    limit = next(c for c in answer.citations if c.source == "document" and c.title == "eachOccurrenceLimit")
    limit.locator = "markdown:char:0-3"
    limit.text = limit.text.replace("Value: 3000000.", "Value: 12345.")
    answer.text += " [missing-id]"
    answer.known_at = "2026-11-01T00:00:00Z"
    scores = _score_answer("mutation", answer, (sample / "submission.md").read_text(),
                           json.loads((sample / "expected-fields.json").read_text()),
                           "3000000", AUGUST, AFTER, answer.ontology_sha256)
    assert {r.category for r in scores if not r.passed} == {
        "temporal-answer", "source-spans", "citation-integrity", "time-and-release",
    }


def test_policy_evidence_suite_scores_every_public_operation(tmp_path, monkeypatch):
    from ontology_fusion.policy_evals import run_policy_evals

    configured = str(tmp_path / "deployment-ontology")
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", configured)
    results = run_policy_evals(ROOT)
    assert os.environ["FUSION_ONTOLOGY_DIR"] == configured
    assert len({r.case_id for r in results}) == len(results) == 12
    assert {r.category for r in results} == {
        "policy-question", "rule-assessment", "abstention", "source-verification", "entity-history",
    }
    assert quality_gate(results), [(r.case_id, r.reason) for r in results if not r.passed]


def test_policy_evidence_gate_rejects_incorrect_success_responses(monkeypatch):
    from fastapi.testclient import TestClient
    import httpx

    from ontology_fusion.policy_evals import run_policy_evals

    request = TestClient.request

    def corrupt(self, method, url, **kwargs):
        response = request(self, method, url, **kwargs)
        if response.status_code != 200:
            return response
        data = response.json()
        if url.endswith("/policy-questions"):
            if data["state"] == "answered":
                data["citations"][-1]["source"]["locator"] = "markdown:char:0-1"
            else:
                data["value"] = {"value": "2000000"}
        elif url.endswith("/gl-minimum-limit"):
            if data["outcome"] == "meets_minimum":
                edge = next(f for f in data["inputs"] if f["slot"]["predicate"].endswith("/HasCoverage"))
                edge["slot"]["object_entity"] = "urn:wrong-coverage"
            data["outcome"] = "meets_minimum"
        elif "/evidence/" in url:
            data["excerpt"] += "x"
        elif url.endswith("/timeline"):
            data["versions"][-1]["recorded_to"] = "2026-11-15T00:00:00.000000Z"
        elif url.endswith("/changes"):
            data["changes"][0]["after"]["value"]["value"] = "2000000"
        return httpx.Response(200, json=data, request=response.request)

    monkeypatch.setattr(TestClient, "request", corrupt)
    results = run_policy_evals(ROOT)
    assert {r.case_id for r in results if r.passed} == {"policy-wrong-candidate"}
    assert not quality_gate(results)
