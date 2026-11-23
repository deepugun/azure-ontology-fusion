"""Reproducible gate: lint, compile, tests, wheel build, one-submission replay."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import mkdtemp
from datetime import datetime, timezone


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(".local/verification"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    demo_output = Path(mkdtemp(prefix="demo-", dir=output))
    commands = [
        [sys.executable, "-m", "ruff", "check", "src", "tests", "scripts", "notebooks"],
        [sys.executable, "-m", "compileall", "-q", "src", "tests", "scripts", "notebooks"],
        # Write case evidence before pytest can stop the gate for the same regression.
        [sys.executable, "scripts/evaluate_api.py", "--output", str(output / "api-evaluation.json")],
        [sys.executable, "-m", "pytest", "-q", "tests", "verification/nebula/test_heat.py",
         "--junitxml=" + str(output / "tests.xml")],
        [sys.executable, "-m", "build", "--wheel", "--no-isolation", "--outdir", str(output / "dist")],
        [sys.executable, "-m", "ontology_fusion.cli", "demo", "--output", str(demo_output)],
    ]
    report = {"created_at": datetime.now(timezone.utc).isoformat(), "sample_count": 1, "live_cloud_tests": "not_run", "checks": []}
    for i, command in enumerate(commands):
        result = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=240)
        (output / f"check-{i + 1}.log").write_text(result.stdout + result.stderr)
        report["checks"].append({"command": command, "exit_code": result.returncode})
        if result.returncode:
            report["status"] = "failed"
            (output / "report.json").write_text(json.dumps(report, indent=2))
            print(result.stdout + result.stderr)
            return result.returncode
    report["status"] = "passed"
    (output / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
