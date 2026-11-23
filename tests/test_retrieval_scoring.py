from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.score_retrieval import Export, Gold, score_retrieval

ROOT = Path(__file__).resolve().parents[1]
SCOPE = {"tenant_id": "t1", "knowledge_base": "insurance", "submission_id": "s1", "principal_id": "reader",
         "valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"}


def hit(eid, *refs):
    return {"evidence_id": eid, "citation_ids": list(refs)}


def dataset():
    question = {"query_id": "q1", "query": "What was the August limit?", "scope": SCOPE.copy()}
    hidden = {**question, "scope": {**SCOPE, "principal_id": "restricted"}}
    gold = {"dataset_id": "fixture-v1", "cases": [
        {**question, "relevant": [hit("a", "p1"), hit("b", "p2")], "forbidden_evidence_ids": ["hidden"],
         "forbidden_citation_ids": ["p-hidden"]},
        {**hidden, "relevant": [], "forbidden_evidence_ids": ["a"], "forbidden_citation_ids": ["p1"]}]}
    fusion = {"dataset_id": gold["dataset_id"], "system": "fusion", "revision": "fixture", "cases": [
        {**question, "hits": [hit("wrong", "x"), hit("a", "p1", "p1"), hit("a", "p-hidden"), hit("b", "p2")]},
        {**hidden, "hits": [hit("a", "p1")]}]}
    nebula = {**deepcopy(fusion), "system": "nebula"}
    nebula["cases"][0]["hits"] = [hit("a", "p1")]
    nebula["cases"][1]["hits"] = []
    return gold, fusion, nebula


def evaluate(values, k=3):
    labels, fusion, nebula = values
    return score_retrieval(Gold.model_validate(labels), Export.model_validate(fusion), Export.model_validate(nebula), k)


def test_ranked_positions_citations_forbidden_and_duplicate_rules():
    report = evaluate(dataset())
    first, hidden = report["systems"]["fusion"]["cases"]
    assert first["ranked_positions"] == 3 and first["duplicate_positions"] == 1
    assert first["recall_at_k"] == first["reciprocal_rank_at_k"] == first["cited_recall_at_k"] == 0.5
    assert first["returned_citations"] == 3 and first["correct_citations"] == 1
    assert first["forbidden_hits_at_k"] == 1 and hidden["forbidden_hits_at_k"] == 1
    assert hidden["recall_at_k"] is None and hidden["reciprocal_rank_at_k"] is None
    summary = report["systems"]["fusion"]["summary"]
    assert summary["mrr_at_k"] == 0.5 and summary["citation_correctness_at_k"] == 0.25
    assert summary["queries"] == 2 and summary["queries_with_relevant_labels"] == 1
    assert summary["queries_with_forbidden_hits"] == summary["forbidden_hits_at_k"] == 2
    other = report["systems"]["nebula"]["summary"]
    assert other["recall_at_k"] == 0.5 and other["mrr_at_k"] == other["citation_correctness_at_k"] == 1
    assert other["forbidden_hits_at_k"] == 0


def test_empty_rankings_score_zero_retrieval_and_undefined_citation_precision():
    gold, fusion, nebula = dataset()
    fusion["cases"][0]["hits"] = []
    fusion["cases"][1]["hits"] = []
    summary = evaluate((gold, fusion, nebula))["systems"]["fusion"]["summary"]
    assert summary["recall_at_k"] == summary["mrr_at_k"] == summary["cited_recall_at_k"] == 0
    assert summary["citation_correctness_at_k"] is None


def test_compatible_timezones_and_export_order_match():
    gold, fusion, nebula = dataset()
    fusion["cases"][0]["scope"] = {**SCOPE, "valid_at": "2026-08-01T01:00:00+01:00"}
    fusion["cases"].reverse()
    assert evaluate((gold, fusion, nebula))["systems"]["fusion"]["summary"]["mrr_at_k"] == 0.5


@pytest.mark.parametrize("field", ["query", "query_id", "tenant_id", "principal_id", "submission_id", "knowledge_base",
                                    "known_at", "valid_at", "dataset_id", "system"])
def test_unmatched_queries_scopes_and_exports_are_rejected(field):
    gold, fusion, nebula = dataset()
    if field in {"query", "query_id"}:
        fusion["cases"][0][field] = "different"
    elif field == "dataset_id":
        fusion[field] = "different"
    elif field == "system":
        fusion[field] = "nebula"
    else:
        value = "2026-10-10T00:00:00Z" if field.endswith("_at") else "different"
        fusion["cases"][0]["scope"] = {**SCOPE, field: value}
    with pytest.raises(ValueError):
        evaluate((gold, fusion, nebula))


@pytest.mark.parametrize("bad", ["empty_gold", "empty_labels", "duplicate_case", "missing_case", "duplicate_relevance",
                                 "empty_refs", "conflicting_evidence", "conflicting_citation", "empty_text"])
def test_rejects_unusable_or_inconsistent_judgments_and_rankings(bad):
    gold, fusion, nebula = dataset()
    case = gold["cases"][0]
    if bad == "empty_gold":
        gold["cases"] = []
    elif bad == "empty_labels":
        case.update(relevant=[], forbidden_evidence_ids=[], forbidden_citation_ids=[])
    elif bad == "duplicate_case":
        fusion["cases"].append(fusion["cases"][0])
    elif bad == "missing_case":
        nebula["cases"].pop()
    elif bad == "duplicate_relevance":
        case["relevant"].append(case["relevant"][0])
    elif bad == "empty_refs":
        case["relevant"][0]["citation_ids"] = []
    elif bad == "conflicting_evidence":
        case["forbidden_evidence_ids"].append("a")
    elif bad == "conflicting_citation":
        case["forbidden_citation_ids"].append("p1")
    else:
        case["query"] = " "
    with pytest.raises(ValueError):
        evaluate((gold, fusion, nebula))


def test_cli_reads_both_export_files_and_preserves_independent_hashes(tmp_path):
    gold, fusion, nebula = dataset()
    args = [sys.executable, str(ROOT / "scripts/score_retrieval.py")]
    for name, content in (("labels", gold), ("fusion", fusion), ("nebula", nebula)):
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(content))
        args.extend(["--" + name, str(path)])
    output = tmp_path / "report.json"
    result = subprocess.run(args + ["--k", "3", "--output", str(output)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    report = json.loads(output.read_bytes())
    assert report["input_sha256"]["labels"] == sha256((tmp_path / "labels.json").read_bytes()).hexdigest()
    assert report["systems"]["fusion"]["summary"]["forbidden_hits_at_k"] == 2
    assert "What was the August limit" not in output.read_text() and '"p-hidden"' not in output.read_text()
    for k, dest in ((0, output), (3, tmp_path / "labels.json")):
        assert subprocess.run(args + ["--k", str(k), "--output", str(dest)], capture_output=True).returncode != 0
