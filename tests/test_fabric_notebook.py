"""Run the notebook's pure transform and CLI on the single approved submission."""

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ontology_fusion.archive import LocalArchive
from ontology_fusion.contracts import Principal, ReviewRecord
from ontology_fusion.fixtures import FixtureModel, LocalMarkdownParser
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.pipeline import Pipeline, scope_prefix
from ontology_fusion.temporal import Scope, SQLiteFactStore

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("promote_to_delta", ROOT / "notebooks/promote_to_delta.py")
notebook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notebook)


def test_delta_transform_and_cli_validate_same_submission_and_graph(tmp_path):
    archive = LocalArchive(tmp_path / "archive")
    bundle = OntologyBundle.load(ROOT / "ontology/baseline")
    principal = Principal(tenant_id="demo-tenant", subject_id="test-steward", roles={"Knowledge.Ingest", "Fact.Approver"}, knowledge_bases={"insurance"})
    pipeline = Pipeline(bundle, archive, SQLiteFactStore(), LocalMarkdownParser(), FixtureModel(json.loads((ROOT / "examples/submission/expected-fields.json").read_text())), clock=lambda: datetime(2026, 11, 1, tzinfo=timezone.utc))
    candidate = pipeline.stage(principal, "insurance", "submission-001", "submission", (ROOT / "examples/submission/submission.md").read_bytes(), "text/markdown")
    assert not candidate["errors"]
    pipeline.approve(principal, "insurance", "submission-001", candidate["run_id"], ReviewRecord(candidate_sha256=candidate["candidate_sha256"], decision="approve", rationale="Synthetic fixture review for integration testing"))
    scope = Scope("demo-tenant", "insurance", "submission-001")
    projection = pipeline.project(scope, "2026-06-01T00:00:00Z", "2026-11-02T00:00:00Z")
    run = archive.root / scope_prefix(scope) / "runs" / candidate["run_id"]
    history = archive.root / projection["history_key"]
    tables = notebook.build_tables(run, history)
    assert len(tables["extracted_fields"]) == 8
    assert tables["extracted_fields"][0]["review_status"] == "committed"
    assert tables["graph_edges"] and tables["graph_literals"]
    assert all(row["tenant_id"] == "demo-tenant" for rows in tables.values() for row in rows)
    assert notebook.build_tables(run, history) == tables
    output = tmp_path / "delta-records.json"
    assert notebook.main(["--run-directory", str(run), "--history-nquads", str(history), "--output", str(output)]) == 0
    assert json.loads(output.read_text()) == tables
    (run / "raw/content.md").write_text("tampered")
    with pytest.raises(ValueError, match="digest mismatch"):
        notebook.build_tables(run, history)
