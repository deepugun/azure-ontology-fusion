"""Compare two complete vocabularies with the native Open Ontologies replacement planner."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from jsonschema import Draft202012Validator

from .contracts import digest
from .open_ontologies_engine import run_engine, verify_engine_version


def _object(**properties):
    return {"type": "object", "properties": properties, "required": list(properties)}


COUNT = {"type": "integer", "minimum": 0}
TERMS = {"type": "array", "items": {"type": "string"}}
TERM_CHANGES = ("added_classes", "removed_classes", "added_properties", "removed_properties",
                "added_individuals", "removed_individuals")
VERDICTS = {
    "conservative_under_rule_table": (True, 0),
    "not_conservative_under_rule_table": (False, 1),
    "undecided_not_an_extension": (None, 2),
    "undecided_scan_truncated": (None, 2),
    "undecided_engine_soundness_violation": (None, 2),
}
CERTIFICATE = _object(verdict={"enum": ["checked", "rejected", "engine_opinion"]},
                      asserted=COUNT, reached_fixpoint={"type": "boolean"},
                      checker_exit={"type": ["integer", "null"]}, theorem={"type": ["string", "null"]})
PLAN = Draft202012Validator(_object(
    **{name: TERMS for name in TERM_CHANGES},
    triple_delta=_object(insertions=COUNT, deletions=COUNT, strategy={"enum": ["delta", "reload"]}),
    blast_radius=_object(triples_affected=COUNT), locked_violations={"type": "array"},
    risk_score={"enum": ["low", "medium", "high"]},
    conservativity=_object(
        ran={"const": True}, format={"const": "oo-conservativity/1"},
        mode={"const": "replacement"}, rule_table={"const": "owl-rl"},
        conservativity_verdict={"enum": list(VERDICTS)},
        conservative_under_rule_table={"type": ["boolean", "null"]}, exit_code={"enum": [0, 1, 2]},
        new_consequences_total=COUNT, new_consequences_over_old_signature_total=COUNT,
        not_examined=COUNT, base_triples_the_proposal_drops=COUNT,
        not_compared_blank_node_bearing=COUNT, engine_soundness_violations={"type": "array"},
        engine_soundness_gate_skipped={"type": ["string", "null"]},
        base_certificate=CERTIFICATE, extended_certificate=CERTIFICATE)))


def run_plan(base_ttl: str, candidate_ttl: str) -> dict:
    """Return the engine's structural and rule-table findings on an isolated, temporary baseline."""
    baseline = base_ttl.encode("utf-8")
    candidate = candidate_ttl.encode("utf-8")
    if max(len(baseline), len(candidate)) > 5_000_000:
        raise ValueError("Open Ontologies plan inputs are limited to 5 MB per vocabulary")
    with TemporaryDirectory(prefix="fusion-plan-") as temp:
        path = Path(temp)
        (path / "baseline.ttl").write_bytes(baseline)
        (path / "candidate.ttl").write_bytes(candidate)
        version = verify_engine_version(path)
        loaded = json.loads(run_engine("open-ontologies", ["load", "baseline.ttl"], path))
        if (not isinstance(loaded, dict) or loaded.get("ok") is not True or "error" in loaded
                or type(loaded.get("triples_loaded")) is not int or loaded["triples_loaded"] < 0):
            raise ValueError("Open Ontologies could not load the planning baseline")
        raw = json.loads(run_engine("open-ontologies", ["plan", "candidate.ttl"], path))

    if not PLAN.is_valid(raw) or "error" in raw:
        raise ValueError("Open Ontologies returned an incomplete or unrecognized plan")
    check = raw["conservativity"]
    verdict = check["conservativity_verdict"]
    if VERDICTS[verdict] != (check["conservative_under_rule_table"], check["exit_code"]):
        raise ValueError("Open Ontologies returned conflicting rule-table verdicts")
    if check["base_certificate"]["asserted"] != loaded["triples_loaded"]:
        raise ValueError("Open Ontologies compared a different baseline")
    if verdict == "undecided_engine_soundness_violation" or check["engine_soundness_violations"]:
        raise ValueError("Open Ontologies reported an engine soundness violation")
    if check["engine_soundness_gate_skipped"] is not None:
        raise ValueError("Open Ontologies did not run its engine soundness check")
    for key in ("base_certificate", "extended_certificate"):
        proof = check[key]
        if not proof["reached_fixpoint"]:
            raise ValueError("Open Ontologies reached its reasoning limit before closure")
        if proof["verdict"] != "checked" or proof["checker_exit"] != 0 or proof["theorem"] != "OOCert.certificate_sound":
            raise ValueError("Open Ontologies could not certify the closures used by the plan")

    delta = raw["triple_delta"]
    metrics = {name: len(raw[name]) for name in TERM_CHANGES}
    metrics.update(
        risk_score=raw["risk_score"], triples_affected=raw["blast_radius"]["triples_affected"],
        triples_inserted=delta["insertions"], triples_deleted=delta["deletions"], strategy=delta["strategy"],
        rule_table=check["rule_table"], conservativity_verdict=verdict,
        conservative_under_rule_table=check["conservative_under_rule_table"],
        new_consequences=check["new_consequences_total"],
        new_consequences_over_old_signature=check["new_consequences_over_old_signature_total"],
        not_examined=check["not_examined"], not_compared_blank_nodes=check["not_compared_blank_node_bearing"],
        base_certificate=check["base_certificate"]["verdict"],
        extended_certificate=check["extended_certificate"]["verdict"],
    )
    return {"engine": "open-ontologies", "engine_version": version,
            "baseline_sha256": digest(baseline), "candidate_sha256": digest(candidate),
            "metrics": metrics, "raw": raw}
