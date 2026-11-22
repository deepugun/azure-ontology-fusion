from pathlib import Path

from fastapi.testclient import TestClient

from ontology_fusion.api import create_app
from ontology_fusion.demo import run_demo
from ontology_fusion.runtime import create_runtime


def test_single_submission_feedback_closes_only_after_approved_correction(tmp_path):
    project = Path(__file__).resolve().parents[1]
    report = run_demo(project, tmp_path)
    assert report["feedback"]["status"] == "resolved"
    runtime = create_runtime(project, tmp_path)
    with TestClient(create_app(runtime)) as client:
        response = client.get("/knowledge/insurance/submissions/submission-001/feedback/" + report["feedback"]["feedback_id"])
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "review_required"  # immutable original submission remains auditable
        assert data["resolution"]["status"] == "resolved"
        assert data["resolution"]["run_id"] == report["correction_run_id"]
        assert data["resolution"]["version_ids"]
