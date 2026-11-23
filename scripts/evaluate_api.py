"""Run the fixed API regression suites or score a reviewed dataset through APIM."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

import httpx

from ontology_fusion.evaluation import EvaluationResult, quality_gate
from ontology_fusion.gateway_quality import GatewayDataset, evaluate_gateway, gateway_url


ROOT = Path(__file__).resolve().parents[1]


class SetupError(ValueError):
    """Operator-facing setup diagnostic containing no submitted data."""


def run_suite(name, run):
    try:
        cases = run()
        if not cases or len({case.case_id for case in cases}) != len(cases):
            raise ValueError("Suite produced missing or duplicate results")
    except Exception as exc:
        # Exception messages can include a dataset, a provider response or request headers.
        reason = type(exc).__name__
        if isinstance(exc, SetupError):
            reason = str(exc)
        elif isinstance(exc, httpx.HTTPStatusError):
            reason = f"HTTP {exc.response.status_code}"
        cases = [EvaluationResult("SETUP", "execution", False, reason)]
    totals = Counter(case.category for case in cases)
    passes = Counter(case.category for case in cases if case.passed)
    return {"suite": name, "status": "passed" if quality_gate(cases) else "failed",
            "passed": sum(passes.values()), "total": len(cases),
            "categories": {key: {"passed": passes[key], "total": totals[key]} for key in sorted(totals)},
            "cases": [asdict(case) for case in cases]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", help="HTTPS APIM REST base ending in /ontology-fusion/v1")
    parser.add_argument("--cases", type=Path, help="Reviewed synthetic gateway dataset")
    parser.add_argument("--output", type=Path, required=True, help="JSON result file to create or replace")
    args = parser.parse_args(argv)
    if (args.gateway is None) != (args.cases is None):
        parser.error("--gateway and --cases must be supplied together")
    if args.cases and args.output.resolve() == args.cases.resolve():
        parser.error("Choose a report path distinct from the input dataset")

    report = {"format": "ontology-fusion/api-evaluation/v1", "started_at": datetime.now(timezone.utc).isoformat(),
              "mode": "gateway_quality" if args.gateway is not None else "offline",
              "openapi_sha256": sha256((ROOT / "deploy/apim/openapi.json").read_bytes()).hexdigest()}
    try:
        revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True)
        report["runner_revision"] = revision.stdout.strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        report["runner_revision"] = None
    if args.gateway is None:
        # Record the exact reviewed fixture and vocabulary files used for replay.
        filenames = sorted((ROOT / "examples/submission").glob("*")) + [
            ROOT / "ontology/baseline" / name for name in ("ontology.ttl", "profile.json", "fabric-bindings.json")]
        report["fixture_sha256"] = {str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
                                    for p in filenames if p.is_file()}
        from ontology_fusion.api_assurance import run_assurance
        from ontology_fusion.api_evals import run_chat_evals
        from ontology_fusion.policy_evals import run_policy_evals
        from ontology_fusion.review_evals import run_review_evals
        suites = [run_suite("chat_quality", lambda: run_chat_evals(ROOT)),
                  run_suite("defensive_assurance", lambda: run_assurance(ROOT)),
                  run_suite("policy_evidence", lambda: run_policy_evals(ROOT)),
                  run_suite("governed_review", lambda: run_review_evals(ROOT))]
    else:
        def run_live():
            try:
                url = gateway_url(args.gateway)
            except ValueError:
                raise SetupError("Supply an HTTPS APIM URL ending in /ontology-fusion/v1") from None
            with args.cases.open("rb") as source:
                raw = source.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise SetupError("Gateway dataset exceeds 256 KiB")
            report["dataset_sha256"] = sha256(raw).hexdigest()
            try:
                dataset = GatewayDataset.model_validate_json(raw)
            except ValueError:
                raise SetupError("Invalid reviewed dataset; check docs/evals/GATEWAY_QUALITY.md") from None
            report["expected_ontology_sha256"] = dataset.ontology_sha256
            token = os.environ.get("ENTRA_API_BEARER_TOKEN")
            if not token:
                raise SetupError("Set ENTRA_API_BEARER_TOKEN for the approved APIM gateway")
            with httpx.Client(base_url=url, follow_redirects=False, timeout=httpx.Timeout(120, connect=10),
                              headers={"Authorization": f"Bearer {token}"}) as client:
                return evaluate_gateway(client, dataset)

        suites = [run_suite("gateway_quality", run_live)]
    report.update(suites=suites, status="passed" if all(s["status"] == "passed" for s in suites) else "failed",
                  finished_at=datetime.now(timezone.utc).isoformat())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write("\n")
            stream.close()
            temporary.replace(args.output)
        finally:
            temporary.unlink(missing_ok=True)
    for suite in suites:
        print(f"{suite['suite']} {suite['passed']}/{suite['total']} {suite['status']}")
    return int(report["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
