from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import digest
from ontology_fusion.demo import run_demo
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import EntityHistoryLimit
from verification.nebula import qualify_positive_join as experiment


ROOT = Path(__file__).resolve().parents[1]
BASE = "/knowledge/insurance/submissions/submission-001"
VALID = "2026-08-01T00:00:00Z"
KNOWN = "2026-11-20T00:00:00Z"
LATER = "2026-11-23T00:00:00Z"


@pytest.fixture
def runtime(tmp_path):
    run_demo(ROOT, tmp_path)
    rt = create_runtime(ROOT, tmp_path)
    try:
        yield rt
    finally:
        rt.pipeline.store.close()


def qualify(runtime, known=KNOWN):
    return experiment.qualify(runtime, demo_principal(), "insurance", "submission-001", VALID, known, experiment.RULE_SHA256)


def test_join_has_exact_premises_and_withdrawal_preserves_old_knowledge(runtime):
    with patch.object(runtime.pipeline.store, "history", side_effect=AssertionError("history union read")):
        before = qualify(runtime)
        assert before["snapshot_sha256"] == digest(before["snapshot"])
        assert before["rule_sha256"] == digest(before["rule"])
        item, = before["derived"]
        edge, kind = item["premises"]
        assert edge["triple"][1] == f"<{experiment.INS.HasCoverage}>"
        assert item["triple"] == [edge["triple"][0], "<urn:ontology-fusion:qualification:hasGeneralLiabilityCoverage>", edge["triple"][2]]
        assert kind["triple"][:2] == [edge["triple"][2], f"<{experiment.INS.CoverageType}>"]
        assert all(premise in before["snapshot"]["inputs"] and len(premise["fact_version_ids"]) == 1 for premise in (edge, kind))
        assert qualify(runtime, "2026-10-01T00:00:00Z")["derived"] == []
        runtime.pipeline.clock = lambda: LATER
        with TestClient(create_app(runtime)) as api:
            proposal = api.post(BASE + "/retractions", json={
                "version_id": edge["fact_version_ids"][0], "reason": "Withdraw the test coverage relationship."})
            proposal.raise_for_status()
            sha = proposal.json()["proposal_sha256"]
            result = api.post(f"{BASE}/retractions/{sha}/review", json={
                "candidate_sha256": sha, "decision": "approve", "rationale": "Verified removal in synthetic source."})
            result.raise_for_status()
            assert result.json()["status"] == "retracted"
        assert qualify(runtime, LATER)["derived"] == []
        assert qualify(runtime) == before


def test_limits_fail_explicitly_and_unknown_pins_cannot_query_facts(runtime, monkeypatch):
    with patch.object(runtime.pipeline.store, "as_of_predicates", side_effect=AssertionError("unapproved read")):
        with pytest.raises(experiment.UnsupportedRule):
            experiment.qualify(runtime, demo_principal(), "insurance", "submission-001", VALID, KNOWN, "rule with negation")
        with pytest.raises(PermissionError):
            experiment.qualify(runtime, demo_principal(), "another-kb", "submission-001", VALID, KNOWN, experiment.RULE_SHA256)
    with patch.object(runtime.pipeline.store, "as_of_predicates", side_effect=EntityHistoryLimit()):
        with pytest.raises(experiment.QualificationLimit, match="snapshot"):
            qualify(runtime)
    with monkeypatch.context() as change:
        change.setattr(experiment, "MAX_JOIN_MATCHES", 1)
        with pytest.raises(experiment.QualificationLimit, match="Join match"):
            qualify(runtime)
    monkeypatch.setattr(experiment, "MAX_DERIVED", 0)
    with pytest.raises(experiment.QualificationLimit, match="Derived triple"):
        qualify(runtime)
