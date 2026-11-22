"""Bind the native ontology review and its RDFS witness to two application bundles."""
from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .application_profile import validate_application_profile
from .contracts import digest
from .ontology import OntologyBundle
from .open_ontologies_certificate import verify_certificate, write_certificate
from .open_ontologies_plan import TERM_CHANGES, run_plan
from .open_ontologies_quality import run_quality

FORMAT = "ontology-fusion/change-review/v1"


def profile_changes(base: OntologyBundle, candidate: OntologyBundle) -> dict:
    """Include the application mappings, which the RDF engine cannot see."""
    old, new = base.profile.model_dump(), candidate.profile.model_dump()
    changed = {}
    for key in sorted(old.keys() | new.keys()):
        if old.get(key) != new.get(key):
            changed[key] = {"before": old.get(key), "after": new.get(key)}
    return changed


def review_change(base: OntologyBundle, candidate: OntologyBundle, output: Path) -> str:
    if output.exists():
        raise FileExistsError("Choose a new change review directory")
    validate_application_profile(candidate.profile)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".review-") as workspace:
        staged = Path(workspace) / "review"
        staged.mkdir()
        quality = run_quality(candidate.ttl)
        plan = run_plan(base.ttl, candidate.ttl)
        certificate = write_certificate(candidate.ttl, staged / "certificate")
        record = {"format": FORMAT, "base_sha256": base.sha256, "candidate_sha256": candidate.sha256,
                  "profile_changes": profile_changes(base, candidate), "quality": quality,
                  "plan": plan, "certificate": certificate}
        checksum = digest(record)
        (staged / "change-review.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        staged.rename(output)
        return checksum


def verify_change(base: OntologyBundle, candidate: OntologyBundle, directory: Path,
                  expected_sha256: str | None = None) -> str:
    record = json.loads((directory / "change-review.json").read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError("Invalid change review document")
    checksum = digest(record)
    if expected_sha256 is not None and checksum != expected_sha256:
        raise ValueError("Change review differs from the steward's reviewed digest")
    if (record.get("format") != FORMAT or record.get("base_sha256") != base.sha256
            or record.get("candidate_sha256") != candidate.sha256):
        raise ValueError("Change review does not match these baseline and candidate bundles")
    if record.get("profile_changes") != profile_changes(base, candidate):
        raise ValueError("Reviewed extraction profile changes differ from the supplied bundles")
    if record.get("quality") != run_quality(candidate.ttl):
        raise ValueError("Candidate quality findings differ from the saved review")
    # Plan IDs, timing and witness examples belong to the original observation.
    # Compare the reproducible metrics and input identities on a fresh engine run.
    new_plan = run_plan(base.ttl, candidate.ttl)
    saved_plan = record.get("plan")
    if not isinstance(saved_plan, dict) or not isinstance(saved_plan.get("raw"), dict):
        raise ValueError("Missing native change plan")
    if any(saved_plan.get(k) != v for k, v in new_plan.items() if k != "raw"):
        raise ValueError("Replayed plan metrics differ from the saved review")
    for key in TERM_CHANGES:
        terms = saved_plan["raw"].get(key)
        if not isinstance(terms, list) or sorted(terms) != sorted(new_plan["raw"][key]):
            raise ValueError("Reviewed vocabulary changes differ from the replayed native plan")
    verified = verify_certificate(candidate.ttl, directory / "certificate")
    if verified != record.get("certificate"):
        raise ValueError("Certificate verification differs from the recorded result")
    return checksum
