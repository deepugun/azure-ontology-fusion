import json
import os
from pathlib import Path
import shutil

import pytest

from ontology_fusion import open_ontologies_plan as planner

TOOLS = os.getenv("OPEN_ONTOLOGIES_BIN_DIR")
native = pytest.mark.skipif(
    not all(shutil.which(binary, path=TOOLS) for binary in ("open-ontologies", "oo-cert")),
    reason="requires Open Ontologies v2.1.0 and the Lean checker",
)
POLICY = """
@prefix ex: <https://example.org/insurance/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
ex:Policy a owl:Class . ex:HasCoverage a owl:ObjectProperty . ex:Policy001 ex:HasCoverage ex:Coverage001 .
"""
DOMAIN = "ex:HasCoverage <http://www.w3.org/2000/01/rdf-schema#domain> ex:Policy ."


@native
def test_native_plan_preserves_new_checked_consequence():
    result = planner.run_plan(POLICY, POLICY + DOMAIN)
    metrics = result["metrics"]
    assert metrics["triples_inserted"] == 1 and metrics["triples_deleted"] == 0
    assert metrics["conservative_under_rule_table"] is False
    assert metrics["new_consequences_over_old_signature"] > 0 and metrics["rule_table"] == "owl-rl"
    rows = result["raw"]["conservativity"]["new_consequences_over_old_signature"]
    assert any(row["rule"] == "rdfs2" and row["warrant"] == "checked" for row in rows)
    assert result["baseline_sha256"] != result["candidate_sha256"]


@native
def test_native_removal_reports_high_risk_and_undecided_extension():
    base = (Path(__file__).resolve().parents[1] / "ontology/baseline/ontology.ttl").read_text()
    result = planner.run_plan(base, "")
    assert result["metrics"]["risk_score"] == "high"
    assert result["metrics"]["conservativity_verdict"] == "undecided_not_an_extension"
    assert result["metrics"]["conservative_under_rule_table"] is None
    assert result["metrics"]["triples_affected"] > 0 and result["metrics"]["removed_classes"] == 3


@pytest.mark.parametrize("report", [{"error": "bad plan"}, {"risk_score": "low"},
                                    {"risk_score": "low", "conservativity": {"ran": False}}])
def test_unrecognized_or_partial_native_output_fails_closed(monkeypatch, report):
    monkeypatch.setattr(planner, "verify_engine_version", lambda path: "2.1.0")
    responses = iter([{"ok": True, "triples_loaded": 0}, report])
    monkeypatch.setattr(planner, "run_engine", lambda *args: json.dumps(next(responses)))
    with pytest.raises(ValueError, match="incomplete or unrecognized"):
        planner.run_plan("", "")


def test_input_budget_precedes_engine_launch(monkeypatch):
    monkeypatch.setattr(planner, "verify_engine_version", lambda path: pytest.fail("engine started"))
    with pytest.raises(ValueError, match="5 MB"):
        planner.run_plan("", "é" * 2_500_001)
