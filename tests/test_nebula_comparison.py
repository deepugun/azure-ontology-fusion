"""The offline comparison reports membership and status drift alongside a changed HEAD."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.check_nebula_comparison import FEATURES, REPO_URL, check


class NebulaComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs").mkdir()
        (self.root / "proof.txt").write_text("fixture", encoding="utf-8")
        self.document = self.root / "docs/NEBULA_COMPARISON.md"
        self.checkout = self.root / "upstream"
        self.folder = self.checkout / FEATURES
        self.folder.mkdir(parents=True)

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.checkout), "-c", "core.hooksPath=/dev/null",
                               "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                               "-c", "commit.gpgSign=false", *args],
                              capture_output=True, text=True, check=True).stdout.strip()

    def registry(self, features):
        lines = []
        for section in ("planned", "archived"):
            lines.append(f"<!-- generated:begin registry:{section} -->")
            for identifier, status, folder in features:
                if status.lower() != section:
                    continue
                (self.folder / folder).mkdir(parents=True, exist_ok=True)
                (self.folder / folder / "README.md").write_text(identifier, encoding="utf-8")
                lines.append(f"| {identifier} | Test | {status} | v1 | `{folder}/` |")
            lines.append(f"<!-- generated:end registry:{section} -->")
        (self.folder / "REGISTRY.md").write_text("\n".join(lines), encoding="utf-8")

    def comparison(self, pin, features):
        lines = [f"Nebula commit `{pin}`. **{len(features)} registered features**",
                 f"| Fusion coverage | {len(features)} | 0 | 0 | 0 |"]
        for identifier, status, folder in features:
            lines.extend([f"### {status} Nebula features",
                          f"| [{identifier}]({REPO_URL}{pin}/{FEATURES}/{folder}/README.md) | Title | {status} "
                          "| Partial | [proof](../proof.txt) |"])
        self.document.write_text("\n".join(lines), encoding="utf-8")

    def test_drift_reports_all_differences_when_revision_changes(self):
        old = [("F0001", "Planned", "F0001-identity"), ("F0002", "Planned", "F0002-history")]
        self.registry(old)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "baseline")
        self.comparison(self.git("rev-parse", "HEAD"), old)
        self.assertEqual(check(self.root, self.checkout)[0], [])
        self.registry([("F0001", "Archived", "archive/F0001-identity"), ("F0003", "Planned", "F0003-citations")])
        self.git("add", ".")
        self.git("commit", "-qm", "next")
        errors = "\n".join(check(self.root, self.checkout)[0])
        for message in ("Upstream HEAD changed", "F0001: status changed", "F0001: README changed",
                        "F0002: removed", "F0003: new upstream feature"):
            self.assertIn(message, errors)
        (self.folder / "archive/F0001-identity/README.md").unlink()
        self.assertIn("missing upstream README", "\n".join(check(self.root, self.checkout)[0]))

    def test_invalid_rows_and_missing_evidence(self):
        pin = "a" * 40
        self.comparison(pin, [("F0001", "Planned", "F0002-other"), ("F0001", "Planned", "F0001-real")])
        self.document.write_text(self.document.read_text().replace("proof.txt", "missing.txt")
                                 .replace(f"{REPO_URL}{pin}", REPO_URL + "main"), encoding="utf-8")
        errors = "\n".join(check(self.root)[0])
        for message in ("duplicate comparison row", "expected the pinned upstream README", "missing or nonlocal evidence",
                        "summary must match"):
            self.assertIn(message, errors)
