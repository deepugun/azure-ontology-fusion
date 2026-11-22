import json
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
import pytest

from ontology_fusion import cli
from ontology_fusion.api import create_app
from ontology_fusion.application_profile import validate_application_profile
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ExtractionProfile, ReviewRecord
from ontology_fusion.ontology import OntologyBundle, release_bundle
from ontology_fusion.pipeline import Pipeline
from ontology_fusion.runtime import create_runtime


ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "ontology" / "baseline"


def profile_dict():
    return ExtractionProfile.model_validate_json((BASELINE / "profile.json").read_text()).model_dump()


def test_structural_vocabulary_can_be_valid_but_unusable_for_ingestion():
    data = profile_dict()
    data["fields"] = [field for field in data["fields"] if field["name"] != "effectiveDate"]
    bundle = OntologyBundle((BASELINE / "ontology.ttl").read_text(), ExtractionProfile.model_validate(data))
    with pytest.raises(ValueError, match="required date field named effectiveDate"):
        Pipeline(bundle, Mock(), Mock(), Mock(), Mock())


@pytest.mark.parametrize(("change", "message"), [
    (lambda data: data["fields"][0].update(required=False), "Identity field"),
    (lambda data: next(f for f in data["fields"] if f["name"] == "expiryDate").update(datatype="string"), "expiryDate"),
    (lambda data: data["relationships"][0].update(range="urn:example:other"), "needs a mapped field"),
    (lambda data: data["fields"][1].update(predicate=data["fields"][0]["predicate"]), "more than once"),
    (lambda data: data["fields"][1].update(domain="relative"), "absolute IRIs"),
    (lambda data: data.update(version=""), "nonempty ontology version"),
])
def test_reject_unusable_profile_with_mapping_error(change, message):
    data = profile_dict()
    change(data)
    with pytest.raises(ValueError, match=message):
        validate_application_profile(ExtractionProfile.model_validate(data))


def test_authorized_tenant_user_with_several_kbs_can_only_query_the_active_release(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    verifier = Mock()
    verifier.verify.return_value = demo_principal().model_copy(update={"knowledge_bases": frozenset({"insurance", "other"})})
    try:
        with TestClient(create_app(runtime, verifier), headers={"Authorization": "Bearer fixture"}) as client:
            assert client.get("/context").json()["knowledge_bases"] == ["insurance"]
            assert client.get("/ontology/insurance").status_code == 200
            assert client.get("/ontology/other").status_code == 403
            verifier.verify.return_value = demo_principal().model_copy(update={"knowledge_bases": frozenset({"other"})})
            assert client.get("/context").status_code == 403
    finally:
        runtime.pipeline.store.close()


def test_validate_and_release_reject_incompatible_profile_before_writing(tmp_path):
    data = profile_dict()
    data["fields"] = [f for f in data["fields"] if f["name"] != "expiryDate"]
    (tmp_path / "profile.json").write_text(json.dumps(data))
    (tmp_path / "ontology.ttl").write_bytes((BASELINE / "ontology.ttl").read_bytes())
    bundle = OntologyBundle.load(tmp_path)
    target = tmp_path / "contracts"
    with pytest.raises(ValueError, match="expiryDate"):
        cli.main(["validate", "--ontology", str(tmp_path), "--output", str(target)])
    review = ReviewRecord(decision="approve", candidate_sha256=bundle.sha256, rationale="Reviewed the application draft.")
    with pytest.raises(ValueError, match="expiryDate"):
        release_bundle(bundle, review, demo_principal(), "insurance", target, [])
    assert not target.exists()


def test_cli_refuses_other_granted_knowledge_base_for_active_release(tmp_path, monkeypatch):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.release_knowledge_base = "insurance"
    principal = demo_principal().model_copy(update={"knowledge_bases": frozenset({"insurance", "other"})})
    verifier = Mock()
    verifier.verify.return_value = principal
    monkeypatch.setattr(cli, "verifier_from_env", lambda: verifier)
    monkeypatch.setattr(cli, "create_runtime", lambda *args, **kwargs: runtime)
    monkeypatch.setenv("ENTRA_API_BEARER_TOKEN", "test-token")
    try:
        with pytest.raises(PermissionError):
            cli.main(["--live", "graph-snapshot", "--knowledge-base", "other", "--submission-id", "submission-001",
                      "--valid-at", "2026-08-01T00:00:00Z", "--known-at", "2026-11-20T00:00:00Z"])
    finally:
        runtime.pipeline.store.close()
