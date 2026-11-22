"""Syntax and editorial findings from the pinned Open Ontologies CLI."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .open_ontologies_engine import run_engine, verify_engine_version


def _report(command: str, directory: Path) -> dict:
    raw = run_engine("open-ontologies", [command, "candidate.ttl"], directory)
    try:
        report = json.loads(raw)
    except ValueError as exc:
        raise ValueError(f"Open Ontologies {command} returned invalid JSON") from exc
    if not isinstance(report, dict) or "error" in report:
        raise ValueError(f"Open Ontologies {command} did not return a successful report")
    return report


def _count(report: dict, name: str) -> int:
    count = report.get(name)
    if type(count) is not int or count < 0:
        raise ValueError(f"Invalid Open Ontologies count for {name}")
    return count


def run_quality(candidate_ttl: str) -> dict:
    """Run syntax validation and all v2.1.0 lint rules with a fresh feedback database."""
    data = candidate_ttl.encode("utf-8")
    if len(data) > 5_000_000:
        raise ValueError("ontology exceeds configured 5 MB input budget")
    with TemporaryDirectory(prefix="fusion-ontology-quality-") as temp:
        directory = Path(temp)
        (directory / "candidate.ttl").write_bytes(data)
        version = verify_engine_version(directory)
        validation = _report("validate", directory)
        triples = _count(validation, "triples")
        statements = _count(validation, "statements")
        if validation.get("ok") is not True or triples > statements:
            raise ValueError("Open Ontologies returned inconsistent syntax validation results")
        lint = _report("lint", directory)

    issues = lint.get("issues")
    issue_count = _count(lint, "issue_count")
    suppressed_count = _count(lint, "suppressed_count")
    if not isinstance(issues, list) or len(issues) != issue_count or suppressed_count:
        raise ValueError("Unexpected Open Ontologies finding counts for a fresh lint run")

    fields = ("type", "severity", "entity", "message")
    for issue in issues:
        if (not isinstance(issue, dict) or
                not all(isinstance(issue.get(key), str) and issue[key].strip() for key in fields)):
            raise ValueError("Incomplete Open Ontologies lint finding")
    # The engine returns query results in store order. Stable ordering makes
    # unchanged findings comparable across repeated reviews of the same input.
    ordered = sorted(issues, key=lambda issue: tuple(issue[key] for key in fields))
    return {
        "version": version,
        "validation": {"ok": True, "triples": triples, "statements": statements},
        "lint": {
            "status": "findings" if issues else "clean",
            "issue_count": issue_count, "suppressed_count": suppressed_count,
            "severity_counts": dict(sorted(Counter(issue["severity"] for issue in issues).items())),
            "rule_counts": dict(sorted(Counter(issue["type"] for issue in issues).items())),
            "issues": ordered,
        },
    }
