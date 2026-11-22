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
