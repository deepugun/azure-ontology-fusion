"""Certificate checks use the upstream v2.1.0 inference and Lean binaries."""
import hashlib
import json
import os
import shutil

import pytest

from ontology_fusion.open_ontologies_certificate import verify_certificate, write_certificate
from ontology_fusion.open_ontologies_engine import run_engine


CANDIDATE = """@prefix e: <https://example.org/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
e:Policy rdfs:subClassOf e:Contract .
e:Policy1 a e:Policy .
"""


@pytest.fixture
def proof(tmp_path):
    binary_path = os.environ.get("OPEN_ONTOLOGIES_BIN_DIR") or os.environ.get("PATH")
    if not all(shutil.which(name, path=binary_path) for name in ("open-ontologies", "oo-cert")):
        pytest.skip("Install Open Ontologies v2.1.0 for native certificate checks")
    directory = tmp_path / "proof"
    return directory, write_certificate(CANDIDATE, directory)


def test_native_rdfs_certificate_is_bound_to_source_and_recheckable(proof):
    directory, report = proof
    assert report["verified"] and report["asserted"] == 2 and report["derivations"] == 1
    assert report["theorem"] == "OOCert.certificate_sound"
    assert verify_certificate(CANDIDATE, directory) == report
    with pytest.raises(ValueError, match="different candidate"):
        verify_certificate(CANDIDATE.replace("Policy1", "Policy2"), directory)


def test_lean_checker_rejects_a_forged_rdfs_conclusion(proof):
    directory, _ = proof
    path = directory / "derivations.tsv"
    path.write_text(path.read_text().replace("<https://example.org/Contract>", "<urn:wrong>", 1))
    with pytest.raises(ValueError, match="oo-cert rejected"):
        verify_certificate(CANDIDATE, directory)


def test_empty_proof_with_forged_manifest_cannot_claim_closure(proof):
    directory, report = proof
    (directory / "derivations.tsv").write_bytes(b"")
    report["files"]["derivations.tsv"] = hashlib.sha256(b"").hexdigest()
    report["derivations"] = 0
    (directory / "manifest.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="complete native RDFS closure"):
        verify_certificate(CANDIDATE, directory)


def test_disallow_remote_operations_and_surface_missing_engine(tmp_path, monkeypatch):
    monkeypatch.setenv("OPEN_ONTOLOGIES_BIN_DIR", str(tmp_path))
    with pytest.raises(ValueError, match="Unsupported"):
        run_engine("open-ontologies", ["pull", "https://example.org/ontology"], tmp_path)
    with pytest.raises(ValueError, match="Install"):
        run_engine("oo-cert", ["a", "b"], tmp_path)
