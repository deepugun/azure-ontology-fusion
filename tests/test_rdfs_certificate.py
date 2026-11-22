"""First-party witness soundness, completeness and stable blank-node identity."""
import hashlib
import json

import pytest
from rdflib import BNode, Graph, Literal, Namespace, RDF, RDFS

from ontology_fusion.rdfs_certificate import verify_certificate, write_certificate
from ontology_fusion.rdfs_reasoning import closure

EX = Namespace("https://example.org/")
CANDIDATE = """@prefix e: <https://example.org/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
e:Policy rdfs:subClassOf e:Contract .
e:Policy1 a e:Policy .
"""


@pytest.fixture
def proof(tmp_path):
    directory = tmp_path / "proof"
    return directory, write_certificate(CANDIDATE, directory)


def test_source_bound_roundtrip(proof):
    directory, report = proof
    assert report["verified"] and report["asserted"] == 2 and report["derivations"] == 1
    assert report["rule_table"] == "fusion-rdfs/1"
    assert verify_certificate(CANDIDATE, directory) == report
    with pytest.raises(ValueError, match="different candidate"):
        verify_certificate(CANDIDATE.replace("Policy1", "Policy2"), directory)


@pytest.mark.parametrize(("key", "value", "error"), [
    ("conclusion", ["<urn:wrong>", "<urn:p>", "<urn:C>"], "conclusion"),
    ("premises", [2, 1], "earlier triple"),
    ("premises", [0, True], "earlier triple"),
    ("rule", "subproperty", "premises do not satisfy"),
])
def test_reject_forged_step(proof, key, value, error):
    directory, _ = proof
    path = directory / "derivations.jsonl"
    step = json.loads(path.read_bytes())
    step[key] = value
    path.write_text(json.dumps(step) + "\n")
    with pytest.raises(ValueError, match=error):
        verify_certificate(CANDIDATE, directory)


def test_forged_manifest_cannot_hide_an_incomplete_witness(proof):
    directory, report = proof
    (directory / "derivations.jsonl").write_bytes(b"")
    report["files"]["derivations.jsonl"] = hashlib.sha256(b"").hexdigest()
    report["derivations"] = 0
    (directory / "manifest.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="incomplete"):
        verify_certificate(CANDIDATE, directory)


def test_canonical_blank_node_witness_and_full_rule_set(tmp_path):
    ttl = """@prefix e: <https://example.org/> .
    @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
    e:immediate rdfs:subPropertyOf e:parent .
    e:parent rdfs:subPropertyOf e:related .
    e:related rdfs:domain e:Person ; rdfs:range e:Agent .
    e:Agent rdfs:subClassOf e:Being .
    e:Being rdfs:subClassOf e:Entity .
    [] e:immediate e:child .
    e:other e:related "literal object" .
    """
    directory = tmp_path / "proof"
    report = write_certificate(ttl, directory)
    steps = [json.loads(line) for line in (directory / "derivations.jsonl").read_bytes().splitlines()]
    assert set(step["rule"] for step in steps) == {"type", "subclass", "subproperty", "property-value", "domain", "range"}
    assert verify_certificate(ttl, directory) == report
    assert write_certificate(ttl, tmp_path / "second") == report
    expanded = closure(Graph().parse(data=ttl, format="turtle"))
    assert (EX.child, RDF.type, EX.Entity) in expanded
    assert (Literal("literal object"), RDF.type, EX.Agent) not in expanded
    assert any(isinstance(node, BNode) for node in expanded.subjects(RDF.type, EX.Person))
    assert (EX.immediate, RDFS.subPropertyOf, EX.related) in expanded


def test_changed_assertion_and_unrelated_source_cannot_verify(proof):
    directory, _ = proof
    path = directory / "assertions.jsonl"
    path.write_bytes(path.read_bytes().replace(b"Policy1", b"Policy2"))
    with pytest.raises(ValueError, match="assertions differ"):
        verify_certificate(CANDIDATE, directory)


def test_manifest_distinguishes_json_types(proof):
    directory, report = proof
    report["verified"] = 1
    (directory / "manifest.json").write_text(json.dumps(report))
    with pytest.raises(ValueError, match="manifest have changed"):
        verify_certificate(CANDIDATE, directory)
