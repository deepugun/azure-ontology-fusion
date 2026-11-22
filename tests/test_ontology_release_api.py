from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace
from unittest.mock import Mock

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import digest
from ontology_fusion.integrations.storage import AzureBlobStore
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.ontology_release_api import RELEASE_FILES, _publish, save_draft
from ontology_fusion.release_integrity import verify_release
from ontology_fusion.runtime import create_runtime

ROOT = Path(__file__).resolve().parents[1]
URL = "/ontology/insurance/"


@pytest.fixture
def workflow(tmp_path):
    runtime = create_runtime(ROOT, tmp_path / "runtime")
    verifier = Mock()
    caller = demo_principal()
    verifier.verify.return_value = caller
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    app = create_app(runtime, verifier)
    with TestClient(app, headers={"Authorization": "Bearer fixture"}) as client:
        base = runtime.pipeline.bundle
        candidate = OntologyBundle(base.ttl, base.profile.model_copy(update={"version": "2.0"}))
        generation = {"status": "review_required", "candidate_sha256": candidate.sha256, "conflicts": []}
        draft = save_draft(runtime.pipeline.archive, caller.tenant_id, "insurance", candidate.ttl,
                           candidate.profile.model_dump(), generation)
        yield client, runtime, verifier, candidate, draft
    runtime.pipeline.store.close()


def test_review_verify_and_publish_immutable_release(workflow, tmp_path):
    client, runtime, _, candidate, draft = workflow
    base = runtime.pipeline.bundle
    body = {"draft_sha256": draft}
    review = client.post(URL + "review-change", json=body)
    assert review.status_code == 200, review.text
    reviewed = review.json()
    assert reviewed["base_sha256"] == base.sha256 and reviewed["candidate_sha256"] == candidate.sha256
    assert reviewed["change_review_sha256"] == digest(reviewed["review"])
    ref = {**body, "change_review_sha256": reviewed["change_review_sha256"]}
    assert client.post(URL + "verify-change", json=ref).json()["verified"]
    approve = {**body, "approval": {"candidate_sha256": candidate.sha256,
        "change_review_sha256": ref["change_review_sha256"], "decision": "approve",
        "rationale": "Reviewed the versioned contract against the currently serving release."}}
    release = client.post(URL + "release", json=approve)
    assert release.status_code == 201, release.text
    package = release.json()
    assert set(package["files"]) == set(RELEASE_FILES)
    out = tmp_path / "download"
    out.mkdir()
    for name, content in package["files"].items():
        (out / name).write_text(content, encoding="utf-8")
    assert verify_release(out, OntologyBundle.load(out), "demo-tenant", "insurance") == "insurance"
    stored = json.loads(runtime.pipeline.archive.read(package["archive_key"]))
    assert stored["files"] == package["files"]
    assert client.post(URL + "release", json=approve).json() == package
    approve["approval"]["rationale"] = "This is a distinct approval record."
    assert client.post(URL + "release", json=approve).status_code == 409
    checksum = reviewed["change_review_sha256"]
    download = client.get(URL + f"drafts/{draft}/reviews/{checksum}")
    assert download.status_code == 200 and json.loads(download.json()["files"]["change-review.json"]) == reviewed["review"]
    assert client.get(URL + f"releases/{candidate.sha256}").json() == package
    runtime.pipeline.bundle = candidate
    assert client.get(URL + f"drafts/{draft}/reviews/{checksum}").json() == download.json()
    runtime.pipeline.bundle = base
    assert runtime.pipeline.bundle.sha256 == base.sha256
    assert client.get("/ontology/insurance").json()["sha256"] == base.sha256


def test_review_respects_steward_scope_conflicts_and_digests(workflow):
    client, runtime, verifier, candidate, draft = workflow
    assert client.post(URL + "verify-change", json={"draft_sha256": draft, "change_review_sha256": "f"*64}).status_code == 404
    assert client.post(URL + "review-change", json={"draft_sha256": "../../etc/foo"}).status_code == 422
    assert client.post(URL.replace("insurance", "another") + "review-change", json={"draft_sha256": draft}).status_code == 403
    caller = demo_principal()
    verifier.verify.return_value = caller.model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    assert client.post(URL + "review-change", json={"draft_sha256": draft}).status_code == 403
    assert client.get(URL + f"drafts/{draft}/reviews/{'f'*64}").status_code == 403
    verifier.verify.return_value = caller.model_copy(update={"roles": frozenset({"Knowledge.Ingest"})})
    assert client.get(URL + f"releases/{candidate.sha256}").status_code == 403
    verifier.verify.return_value = caller.model_copy(update={"tenant_id": "other-tenant"})
    assert client.post(URL + "review-change", json={"draft_sha256": draft}).status_code == 404
    verifier.verify.return_value = caller
    for conflicts, sha in (([{"iri": "urn:conflict"}], candidate.sha256), ([], "f"*64)):
        blocked = save_draft(runtime.pipeline.archive, caller.tenant_id, "insurance", candidate.ttl,
            candidate.profile.model_dump(), {"status": "review_required", "conflicts": conflicts, "candidate_sha256": sha})
        assert client.post(URL + "review-change", json={"draft_sha256": blocked}).status_code == 422


def test_verification_rejects_changed_baseline_and_tampered_witness(workflow):
    client, runtime, _, candidate, draft = workflow
    receipt = client.post(URL + "review-change", json={"draft_sha256": draft}).json()
    ref = {"draft_sha256": draft, "change_review_sha256": receipt["change_review_sha256"]}
    old = runtime.pipeline.bundle
    runtime.pipeline.bundle = candidate
    assert client.post(URL + "verify-change", json=ref).status_code == 422
    runtime.pipeline.bundle = old
    saved = next(runtime.pipeline.archive.root.rglob(receipt["change_review_sha256"] + ".json"))
    files = json.loads(saved.read_text())
    files["certificate/assertions.jsonl"] = ""
    saved.write_text(json.dumps(files))
    assert client.post(URL + "verify-change", json=ref).status_code == 422
    approval = {**ref, "candidate_sha256": candidate.sha256, "decision": "approve", "rationale": "Review the exact witness."}
    del approval["draft_sha256"]
    assert client.post(URL + "release", json={"draft_sha256": draft, "approval": approval}).status_code == 422


@pytest.mark.parametrize("different", [False, True])
def test_concurrent_release_writers_resolve_azure_blob_create_only_race(different):
    barrier, lock = Barrier(2), Lock()
    values = {}

    class Blob:
        def get_blob_properties(self):
            if "bytes" not in values:
                raise ResourceNotFoundError("missing")
            return SimpleNamespace(size=len(values["bytes"]))

        def download_blob(self):
            return SimpleNamespace(readall=lambda: values["bytes"])

        def upload_blob(self, data, *, overwrite, **kwargs):
            assert overwrite is False
            barrier.wait(timeout=5)
            with lock:
                if "bytes" in values:
                    raise ResourceExistsError("already present")
                values["bytes"] = data

        url = "https://fixture.blob.core.windows.net/ontology/release"

    service = Mock()
    service.get_blob_client.return_value = Blob()
    archive = AzureBlobStore(service, "ontology")
    def publish(version):
        try:
            _publish(archive, "reviewed/release.json", {"version": version})
            return 201
        except HTTPException as exc:
            return exc.status_code
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(pool.map(publish, [1, 2 if different else 1]))
    assert codes == ([201, 409] if different else [201, 201])
