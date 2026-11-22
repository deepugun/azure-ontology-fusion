import json
from pathlib import Path
import shutil

import pytest

from ontology_fusion import open_ontologies_quality as quality


REPO = Path(__file__).resolve().parents[1]
TOOL_PRESENT = shutil.which("open-ontologies") is not None


@pytest.mark.skipif(not TOOL_PRESENT, reason="requires the pinned Open Ontologies CLI")
def test_pinned_tool_reports_clean_baseline_and_actual_rule_findings():
    baseline = quality.run_quality((REPO / "ontology/baseline/ontology.ttl").read_text())
    assert baseline["validation"]["triples"] > 0
    assert baseline["lint"]["status"] == "clean"
    assert baseline["lint"]["issues"] == []
    graph = """@prefix ex: <https://example.org/> .
    @prefix owl: <http://www.w3.org/2002/07/owl#> .
    ex:X a owl:Class .
    ex:P a owl:DatatypeProperty .
    ex:X a owl:Class .
    """
    findings = quality.run_quality(graph)
    assert findings["validation"] == {"ok": True, "triples": 2, "statements": 3}
    lint = findings["lint"]
    assert lint["issue_count"] == 3 and lint["suppressed_count"] == 0
    assert lint["status"] == "findings"
    assert lint["severity_counts"] == {"warning": 2, "info": 1}
    assert lint["rule_counts"] == {"missing_label": 1, "missing_comment": 1, "missing_domain": 1}
    assert {issue["entity"] for issue in lint["issues"]} == {"<https://example.org/P>", "<https://example.org/X>"}


@pytest.mark.skipif(not TOOL_PRESENT, reason="requires the pinned Open Ontologies CLI")
def test_invalid_turtle_fails_review():
    with pytest.raises(ValueError):
        quality.run_quality('a } b {')


@pytest.mark.parametrize(("validation", "lint"), [
    ({"ok": True, "triples": 2, "statements": 1}, {}),
    ({"ok": True, "triples": True, "statements": 1}, {}),
    ({"ok": True, "triples": 1, "statements": 1}, {"issue_count": 1, "issues": [], "suppressed_count": 0}),
    ({"ok": True, "triples": 1, "statements": 1}, {"issue_count": 1, "issues": [{}], "suppressed_count": 0}),
    ({"ok": True, "triples": 1, "statements": 1}, {"issue_count": 0, "issues": [], "suppressed_count": 1}),
])
def test_inconsistent_engine_output_fails_review(monkeypatch, validation, lint):
    monkeypatch.setattr(quality, "verify_engine_version", lambda directory: "2.1.0")
    monkeypatch.setattr(quality, "run_engine", lambda binary, args, directory:
                        json.dumps(validation if args[0] == "validate" else lint))
    with pytest.raises(ValueError):
        quality.run_quality("")
