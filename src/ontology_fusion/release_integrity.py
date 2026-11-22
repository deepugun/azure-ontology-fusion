"""Verify a release directory produced by the ontology stewardship workflow."""
import json
from pathlib import Path

from .application_profile import validate_application_profile
from .contracts import OntologyReviewRecord, identifier
from .ontology import OntologyBundle, canonical_ttl, parse_ttl


def verify_release(directory: Path, bundle: OntologyBundle, tenant: str,
                   knowledge_base: str | None = None) -> str:
    manifest = json.loads((directory / "manifest.json").read_text())
    review = OntologyReviewRecord.model_validate(manifest["review"])
    if (review.decision != "approve" or review.candidate_sha256 != bundle.sha256
            or manifest["sha256"] != bundle.sha256 or manifest["version"] != bundle.profile.version):
        raise ValueError("Release version, digest or approval differs from the configured bundle")
    if not isinstance(manifest["reviewer"], str) or not manifest["reviewer"].strip():
        raise ValueError("Release manifest must identify its reviewer")
    approved_kb = identifier(manifest["knowledge_base"])
    if manifest["tenant"] != tenant or (knowledge_base is not None and approved_kb != knowledge_base):
        raise ValueError("Release belongs to a different tenant or knowledge base")
    schema = json.loads((directory / "extraction.schema.json").read_text())
    if schema != bundle.extraction_schema():
        raise ValueError("Released extraction schema differs from the approved bundle")
    shapes = parse_ttl((directory / "shapes.ttl").read_text())
    if canonical_ttl(shapes) != canonical_ttl(bundle.shapes()):
        raise ValueError("Released SHACL shapes differ from the approved bundle")
    validate_application_profile(bundle.profile)
    return approved_kb
