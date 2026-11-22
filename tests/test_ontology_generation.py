import json
from pathlib import Path

import httpx
import pytest
from rdflib import RDF, OWL, URIRef

from ontology_fusion import cli
from ontology_fusion.contracts import digest
from ontology_fusion.integrations import foundry
from ontology_fusion.ontology import OntologyBundle, generate_ontology, parse_ttl

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "ontology/baseline"
SAMPLE = ROOT / "examples/submission"
NS = "https://example.org/insurance/"
TERM = NS + "Endorsement"


def write_json(path, data):
    path.write_text(json.dumps(data))
    return path


def test_model_http_to_governed_executable_release(monkeypatch, tmp_path):
    calls = []
    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        contract = body["response_format"]["json_schema"]
        assert contract["name"] == "ontology_proposals" and contract["strict"]
        root = contract["schema"]
        item = root["properties"]["concepts"]["items"]
        for schema in (root, item):
            assert set(schema["required"]) == set(schema["properties"])
            assert schema["additionalProperties"] is False
        markdown = body["messages"][-1]["content"]
        start = markdown.index("Endorsement")
        data = {"concepts": [{"iri": TERM, "kind": "Class", "label": "Endorsement",
            "definition": "A change to an insurance policy.", "domain": None, "range": None,
            "quote": "Endorsement", "start": start, "end": start + len("Endorsement")}]}
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop",
            "message": {"content": json.dumps(data)}}]})

    constructor = foundry.FoundryClient
    def model(endpoint, deployment, token):
        return constructor(endpoint, deployment, lambda _: "offline-token",
                           client=httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(foundry, "FoundryClient", model)
    monkeypatch.setattr(cli, "azure_credential", lambda: None)
    monkeypatch.setenv("AZURE_OPENAI_ENDPOINT", "https://demo.openai.azure.com")
    monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "test")
    discovered, draft = tmp_path / "discovered", tmp_path / "draft"
    assert cli.main(["--live", "discover-corpus", "--corpus", str(SAMPLE), "--namespace", NS,
                     "--approved-ttl", str(BASE / "ontology.ttl"), "--output", str(discovered)]) == 0
    assert len(calls) == 1
    generate_args = ["generate-ontology", "--discovery", str(discovered / "discovery.json"),
                     "--base-ttl", str(BASE / "ontology.ttl"), "--profile", str(BASE / "profile.json")]
    assert cli.main([*generate_args, "--output", str(draft)]) == 0
    bundle = OntologyBundle.load(draft)
    assert (URIRef(TERM), RDF.type, OWL.Class) in bundle.graph
    report = json.loads((draft / "generation.json").read_text())
    assert report["candidate_sha256"] == bundle.sha256
    evidence = report["extensions"][0]["evidence"][0]
    assert evidence["quote"] == "Endorsement" and evidence["sha256"] == digest((SAMPLE / "submission.md").read_bytes())
    assert not (draft / "manifest.json").exists()
    contracts = tmp_path / "contracts"
    assert cli.main(["validate", "--ontology", str(draft), "--output", str(contracts)]) == 0
    assert json.loads((contracts / "extraction.schema.json").read_text()) == bundle.extraction_schema()
    review = tmp_path / "review.json"
    decision = {"decision": "approve", "rationale": "Synthetic steward reviewed the generated vocabulary."}
    destination = tmp_path / "release"
    release = ["release", "--ontology", str(draft), "--conflicts", str(draft / "generation.json"),
               "--knowledge-base", "insurance", "--output", str(destination), "--review", str(review)]
    write_json(review, decision | {"candidate_sha256": "different-draft"})
    with pytest.raises(ValueError, match="exact bundle digest"):
        cli.main(release)
    write_json(review, decision | {"candidate_sha256": bundle.sha256})
    another_report = write_json(tmp_path / "another-generation.json", {**report, "candidate_sha256": "older"})
    with pytest.raises(ValueError, match="exact release candidate"):
        cli.main([*release, "--conflicts", str(another_report)])
    assert cli.main(release) == 0
    assert OntologyBundle.load(destination).sha256 == bundle.sha256
    with pytest.raises(FileExistsError):
        cli.main(release)
    with pytest.raises(ValueError, match="same base ontology"):
        generate_ontology(discovered / "discovery.json", tmp_path / "wrong-base")


def test_standalone_vocab_then_compose_with_fabric_and_supplied_profile(tmp_path):
    vocabulary = tmp_path / "vocabulary"
    generate_ontology(SAMPLE / "corpus-ontology.ttl", vocabulary)
    assert (vocabulary / "ontology.ttl").exists()
    assert not (vocabulary / "profile.json").exists()
    draft = tmp_path / "merged"
    report = generate_ontology(vocabulary / "ontology.ttl", draft, fabric_ttl=SAMPLE / "fabric-ontology.ttl",
                               profile_path=BASE / "profile.json")
    assert report["discovery_format"] == "standalone_turtle"
    assert report["candidate_sha256"] == OntologyBundle.load(draft).sha256
    with pytest.raises(FileExistsError):
        generate_ontology(vocabulary / "ontology.ttl", draft)


def test_conflicted_corpus_ttl_companion_cannot_erase_review_decisions(tmp_path):
    write_json(tmp_path / "discovery.json", {"extensions": [], "proposed_ttl": "", "proposals": [],
               "existing_matches": [], "conflicts": [{"iri": TERM}], "unsupported": [], "coverage": {}})
    ttl = tmp_path / "extensions.ttl"
    ttl.write_text("")
    draft = tmp_path / "conflicted"
    code = cli.main(["generate-ontology", "--discovery", str(ttl), "--base-ttl", str(BASE / "ontology.ttl"),
                     "--profile", str(BASE / "profile.json"), "--output", str(draft)])
    assert code == 1
    report = json.loads((draft / "generation.json").read_text())
    assert report["conflicts"] == [{"iri": TERM}] and report["candidate_sha256"] is None
    assert not (draft / "profile.json").exists()
    ttl.write_text("<urn:a> a <urn:b> .")
    with pytest.raises(ValueError, match="disagrees"):
        generate_ontology(ttl, tmp_path / "tampered")


def test_proposals_and_reconciliation_report_inputs(tmp_path):
    proposals = write_json(tmp_path / "proposals.json", [{"iri": TERM, "kind": "Class", "label": "Endorsement",
        "definition": "Policy change", "evidence": [{"source_id": "submission", "locator": "char:0-11",
                                                    "quote": "Endorsement", "sha256": "x" * 64}]}])
    draft = tmp_path / "from-list"
    assert generate_ontology(proposals, draft)["proposals"] == json.loads(proposals.read_text())
    assert (URIRef(TERM), RDF.type, OWL.Class) in parse_ttl((draft / "ontology.ttl").read_text())
    reconciled = tmp_path / "reconciled"
    assert cli.main(["reconcile", "--corpus", str(SAMPLE / "corpus-ontology.ttl"),
                     "--fabric", str(SAMPLE / "fabric-ontology.ttl"), "--output", str(reconciled)]) == 0
    assert generate_ontology(reconciled / "reconciliation.json", tmp_path / "from-report",
                             profile_path=BASE / "profile.json")["candidate_sha256"]
