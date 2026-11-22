"""Steward operations on scoped, immutable draft, review and release artifacts."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import Field

from .archive import put_json
from .change_review import review_change, verify_change
from .contracts import Contract, ExtractionProfile, OntologyReviewRecord, digest, identifier
from .ontology import OntologyBundle, release_bundle
from .pipeline import read_optional
from .rdfs_certificate import FILES as WITNESS_FILES
from .rdfs_certificate import verify_certificate
from .release_integrity import verify_release

Sha256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
MAX_ARTIFACT_BYTES = 24 * 1024 * 1024
REVIEW_FILES = ("change-review.json", "certificate/manifest.json", *("certificate/" + f for f in WITNESS_FILES))
RELEASE_FILES = ("ontology.ttl", "profile.json", "shapes.ttl", "extraction.schema.json", "manifest.json")


class DraftReference(Contract):
    draft_sha256: Sha256


class VerifyRequest(DraftReference):
    change_review_sha256: Sha256


class ApprovedChange(OntologyReviewRecord):
    candidate_sha256: Sha256
    change_review_sha256: Sha256


class ReleaseRequest(DraftReference):
    approval: ApprovedChange


class VerifiedChange(VerifyRequest):
    base_sha256: Sha256
    candidate_sha256: Sha256
    verified: bool


class ChangeReview(VerifyRequest):
    base_sha256: Sha256
    candidate_sha256: Sha256
    review: dict


class ArchivedChange(VerifyRequest):
    base_sha256: Sha256
    candidate_sha256: Sha256
    files: dict[str, str]


class PublishedOntology(DraftReference):
    archive_key: str
    manifest: dict
    files: dict[str, str]


def _check_size(record):
    if len(json.dumps(record, sort_keys=True, indent=2, ensure_ascii=False).encode()) > MAX_ARTIFACT_BYTES:
        raise ValueError("Ontology artifact exceeds the 24 MiB package budget")


def _prefix(tenant: str, knowledge_base: str) -> str:
    return f"tenants/{identifier(tenant)}/knowledge/{identifier(knowledge_base)}/ontology"


def draft_key(tenant: str, knowledge_base: str, draft_sha256: str) -> str:
    return f"{_prefix(tenant, knowledge_base)}/drafts/{identifier(draft_sha256)}.json"


def save_draft(archive, tenant: str, knowledge_base: str, ontology_ttl: str,
               profile: dict | None, generation: dict) -> str:
    draft = {"ontology_ttl": ontology_ttl, "profile": profile, "generation": generation}
    _check_size(draft)
    checksum = digest(draft)
    put_json(archive, draft_key(tenant, knowledge_base, checksum), draft)
    return checksum


def _load(archive, key):
    record = read_optional(archive, key)
    if record is None:
        raise FileNotFoundError("Scoped ontology artifact was not found")
    return record


def _review_key(prefix, draft_sha256, change_review_sha256):
    return f"{prefix}/change-reviews/{draft_sha256}/{change_review_sha256}.json"


def _restore_review(archive, key, directory):
    files = _load(archive, key)
    if (not isinstance(files, dict) or set(files) != set(REVIEW_FILES)
            or not all(isinstance(content, str) for content in files.values())):
        raise ValueError("Invalid archived change review")
    _check_size(files)
    (directory / "certificate").mkdir(parents=True)
    for name in REVIEW_FILES:
        (directory / name).write_text(files[name], encoding="utf-8")
    return files


def _publish(archive, key, package):
    previous = read_optional(archive, key)
    if previous is None:
        try:
            put_json(archive, key, package)
            return
        except Exception:
            # Resolve a concurrent winner or an upload that committed before a transport error.
            previous = read_optional(archive, key)
            if previous is None:
                raise
    if previous != package:
        raise HTTPException(409, "This candidate already has a different immutable release")


def register_release(app, runtime, principal):

    def steward(knowledge_base: str, caller=Depends(principal)):
        caller.require("Ontology.Steward", knowledge_base)
        return caller

    def candidate(caller, knowledge_base, checksum):
        draft = _load(runtime.pipeline.archive, draft_key(caller.tenant_id, knowledge_base, checksum))
        if not isinstance(draft, dict) or digest(draft) != checksum:
            raise ValueError("Draft content differs from its digest")
        report = draft.get("generation")
        if (not isinstance(report, dict) or report.get("status") != "review_required"
                or report.get("conflicts") != [] or not isinstance(draft.get("profile"), dict)):
            raise ValueError("A conflict-free generated draft with an executable profile is required")
        bundle = OntologyBundle(draft["ontology_ttl"], ExtractionProfile.model_validate(draft["profile"]))
        if report.get("candidate_sha256") != bundle.sha256:
            raise ValueError("Generation report differs from the candidate bundle")
        return bundle

    @app.post("/ontology/{knowledge_base}/review-change", operation_id="review_ontology_change")
    def review(knowledge_base: str, body: DraftReference, caller=Depends(steward)) -> ChangeReview:
        """Compare a generated draft against the current serving ontology and retain its witness."""
        base, archive = runtime.pipeline.bundle, runtime.pipeline.archive
        new = candidate(caller, knowledge_base, body.draft_sha256)
        prefix = _prefix(caller.tenant_id, knowledge_base)
        with TemporaryDirectory() as temp:
            review_dir = Path(temp) / "review"
            checksum = review_change(base, new, review_dir)
            files = {name: (review_dir / name).read_text(encoding="utf-8") for name in REVIEW_FILES}
        _check_size(files)
        put_json(archive, _review_key(prefix, body.draft_sha256, checksum), files)
        return {"draft_sha256": body.draft_sha256, "base_sha256": base.sha256, "candidate_sha256": new.sha256,
                "change_review_sha256": checksum, "review": json.loads(files["change-review.json"])}

    @app.post("/ontology/{knowledge_base}/verify-change", operation_id="verify_ontology_change")
    def verify(knowledge_base: str, body: VerifyRequest, caller=Depends(steward)) -> VerifiedChange:
        """Replay the saved review and check the inference witness against this serving baseline."""
        base, archive = runtime.pipeline.bundle, runtime.pipeline.archive
        new = candidate(caller, knowledge_base, body.draft_sha256)
        prefix = _prefix(caller.tenant_id, knowledge_base)
        with TemporaryDirectory() as temp:
            review_dir = Path(temp) / "review"
            _restore_review(archive, _review_key(prefix, body.draft_sha256, body.change_review_sha256), review_dir)
            verify_change(base, new, review_dir, body.change_review_sha256)
        return {"verified": True, **body.model_dump(), "base_sha256": base.sha256, "candidate_sha256": new.sha256}

    @app.post("/ontology/{knowledge_base}/release", status_code=201, operation_id="publish_ontology_release")
    def publish(knowledge_base: str, body: ReleaseRequest, caller=Depends(steward)) -> PublishedOntology:
        """Publish a verified, steward-approved release as one immutable archive object."""
        base, archive = runtime.pipeline.bundle, runtime.pipeline.archive
        new = candidate(caller, knowledge_base, body.draft_sha256)
        prefix = _prefix(caller.tenant_id, knowledge_base)
        with TemporaryDirectory() as temp:
            review_dir, release_dir = Path(temp) / "review", Path(temp) / "release"
            key = _review_key(prefix, body.draft_sha256, body.approval.change_review_sha256)
            _restore_review(archive, key, review_dir)
            manifest = release_bundle(new, body.approval, caller, knowledge_base, release_dir, [],
                                      base=base, change_review_dir=review_dir)
            verify_release(release_dir, new, caller.tenant_id, knowledge_base)
            files = {name: (release_dir / name).read_text(encoding="utf-8") for name in RELEASE_FILES}

        key = f"{prefix}/releases/{new.sha256}.json"
        package = {"draft_sha256": body.draft_sha256, "manifest": manifest, "files": files}
        _check_size(package)
        _publish(archive, key, package)
        return {"archive_key": key, **package}

    @app.get("/ontology/{knowledge_base}/drafts/{draft_sha256}/reviews/{change_review_sha256}",
             operation_id="download_ontology_change_review")
    def download_review(knowledge_base: str, draft_sha256: Sha256, change_review_sha256: Sha256,
                        caller=Depends(steward)) -> ArchivedChange:
        """Retrieve a saved review and its verified witness, including historical reviews."""
        new = candidate(caller, knowledge_base, draft_sha256)
        prefix = _prefix(caller.tenant_id, knowledge_base)
        with TemporaryDirectory() as temp:
            directory = Path(temp) / "review"
            files = _restore_review(runtime.pipeline.archive, _review_key(prefix, draft_sha256, change_review_sha256),
                                    directory)
            record = json.loads(files["change-review.json"])
            if digest(record) != change_review_sha256 or record.get("candidate_sha256") != new.sha256:
                raise ValueError("Stored change review differs from its requested identity")
            if digest(verify_certificate(new.ttl, directory / "certificate")) != digest(record.get("certificate")):
                raise ValueError("Archived witness differs from the saved review")
        return {"draft_sha256": draft_sha256, "change_review_sha256": change_review_sha256,
                "candidate_sha256": new.sha256, "base_sha256": record["base_sha256"], "files": files}

    @app.get("/ontology/{knowledge_base}/releases/{candidate_sha256}", operation_id="download_ontology_release")
    def download_release(knowledge_base: str, candidate_sha256: Sha256,
                         caller=Depends(principal)) -> PublishedOntology:
        """Retrieve the exact files of an approved release within the reader's tenant and knowledge base."""
        caller.require("Knowledge.Read", knowledge_base)
        key = f"{_prefix(caller.tenant_id, knowledge_base)}/releases/{candidate_sha256}.json"
        package = _load(runtime.pipeline.archive, key)
        contents = PublishedOntology.model_validate({**package, "archive_key": key})
        files = contents.files
        _check_size(package)
        if set(files) != set(RELEASE_FILES) or json.loads(files["manifest.json"]) != contents.manifest:
            raise ValueError("Archived release has inconsistent artifacts")
        with TemporaryDirectory() as temp:
            directory = Path(temp)
            for name in RELEASE_FILES:
                (directory / name).write_text(files[name], encoding="utf-8")
            new = OntologyBundle.load(directory)
            if new.sha256 != candidate_sha256:
                raise ValueError("Archived bundle differs from the requested digest")
            verify_release(directory, new, caller.tenant_id, knowledge_base)
        return contents
