"""Exercise in-process ontology generation, change review, replay and release."""
import json
from pathlib import Path

import pytest

from ontology_fusion import cli
from ontology_fusion.auth import demo_principal
from ontology_fusion.change_review import profile_changes
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.release_integrity import verify_release

BASE = Path(__file__).resolve().parents[1] / "ontology" / "baseline"


def test_profile_only_change_is_visible():
    base = OntologyBundle.load(BASE)
    updated = OntologyBundle(base.ttl, base.profile.model_copy(update={"version": "2"}))
    assert profile_changes(base, updated) == {"version": {"before": base.profile.version, "after": "2"}}


def test_table_to_change_review_and_release(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    source = tmp_path / "source.csv"
    source.write_text("region,offices\nNorth,3\nSouth,8\n")
    table, candidate, review = (tmp_path / part for part in ("table", "candidate", "review"))
    assert cli.main(["discover-table", "--csv", str(source), "--namespace", "https://example.org/regional/",
                     "--class-name", "Region", "--output", str(table)]) == 0
    assert cli.main(["generate-ontology", "--discovery", str(table / "ontology.ttl"),
                     "--base-ttl", str(BASE / "ontology.ttl"), "--profile", str(BASE / "profile.json"),
                     "--output", str(candidate)]) == 0
    capsys.readouterr()
    pair = ["--base", str(BASE), "--candidate", str(candidate)]
    assert cli.main(["review-change", *pair, "--output", str(review)]) == 0
    summary = json.loads(capsys.readouterr().out)
    checksum = summary["change_review_sha256"]
    report_path = review / "change-review.json"
    original = report_path.read_text()
    report = json.loads(original)
    assert report["plan"]["metrics"]["triples_inserted"] > 0
    assert report["certificate"]["verified"]
    assert cli.main(["verify-change", *pair, "--review-dir", str(review), "--expected-sha256", checksum]) == 0

    out, approval = tmp_path / "release", tmp_path / "approval.json"
    decision = {"candidate_sha256": summary["candidate_sha256"], "decision": "approve",
                "rationale": "Steward checked the measured change to the regional vocabulary."}
    release = ["release", "--ontology", str(candidate), "--knowledge-base", "insurance",
               "--conflicts", str(candidate / "generation.json"), "--review", str(approval), "--output", str(out)]
    with_review = [*release, "--base", str(BASE), "--change-review", str(review)]
    approval.write_text(json.dumps(decision))
    with pytest.raises(ValueError, match="change_review_sha256"):
        cli.main(with_review)
    approval.write_text(json.dumps({**decision, "change_review_sha256": checksum}))
    with pytest.raises(ValueError, match="review directory"):
        cli.main(release)
    report["plan"]["metrics"]["triples_inserted"] += 1
    report_path.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="steward's reviewed digest"):
        cli.main(with_review)
    with pytest.raises(ValueError, match="Replayed change plan"):
        cli.main(["verify-change", *pair, "--review-dir", str(review)])
    assert not out.exists()
    report_path.write_text(original)
    assert cli.main(with_review) == 0
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["base_sha256"] == summary["base_sha256"]
    assert manifest["review"]["change_review_sha256"] == checksum
    assert verify_release(out, OntologyBundle.load(out), demo_principal().tenant_id, "insurance") == "insurance"


def test_retired_review_requires_a_new_steward_decision(tmp_path):
    from ontology_fusion.change_review import verify_change

    bundle = OntologyBundle.load(BASE)
    (tmp_path / "change-review.json").write_text(json.dumps({"format": "ontology-fusion/change-review/v1"}))
    with pytest.raises(ValueError, match="obtain approval"):
        verify_change(bundle, bundle, tmp_path)
