"""Check the Fusion feature comparison against local evidence and an optional Nebula checkout."""
import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/gajakannan/nebula-insurance-brain/blob/"
FEATURES = "planning-mds/features"
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
FEATURE_ID = re.compile(r"F[0-9]{4}")


def local_file(root, path):
    path = path.resolve()
    return path.is_relative_to(root.resolve()) and path.is_file()


def comparison(root, errors):
    doc = root / "docs/NEBULA_COMPARISON.md"
    body = doc.read_text(encoding="utf-8")
    match = re.search(r"Nebula commit `([0-9a-f]{40})`", body)
    if not match:
        raise ValueError("Comparison must name a full pinned Nebula commit.")
    pin = match[1]
    prefix = REPO_URL + pin + "/"
    rows = {}
    coverage = Counter()
    section = None
    for number, line in enumerate(body.splitlines(), 1):
        if line.startswith("#"):
            heading = re.fullmatch(r"### (\w+) Nebula features", line)
            section = heading[1] if heading else None
        if not section or not line.startswith("|") or line.startswith(("| Feature |", "| ---")):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        feature = LINK.fullmatch(cells[0])
        if len(cells) != 5 or not feature or not FEATURE_ID.fullmatch(feature[1]):
            errors.append(f"Line {number}: expected a five-column row starting with a linked feature ID.")
            continue
        identifier, url = feature.groups()
        if identifier in rows:
            errors.append(f"{identifier}: duplicate comparison row.")
        status = cells[2]
        coverage[cells[3]] += 1
        if status != section:
            errors.append(f"{identifier}: row status {status!r} differs from section {section!r}.")
        path = url.removeprefix(prefix)
        archive = "archive/" if status == "Archived" else ""
        if not url.startswith(prefix) or not re.fullmatch(fr"{FEATURES}/{archive}{identifier}-[\w.-]+/README\.md", path):
            errors.append(f"{identifier}: expected the pinned upstream README for this feature and status.")
        evidence = LINK.findall(cells[4])
        if not evidence:
            errors.append(f"{identifier}: missing Fusion evidence link.")
        for _, target in evidence:
            relative = target.partition("#")[0]
            if not relative or Path(relative).is_absolute() or not local_file(root, doc.parent / relative):
                errors.append(f"{identifier}: missing or nonlocal evidence file {target!r}.")
        rows[identifier] = (status, path)
    count = re.search(r"\*\*(\d+) registered features\*\*", body)
    if not rows or not count or int(count[1]) != len(rows):
        errors.append(f"Comparison summary must match the {len(rows)} distinct feature rows.")
    categories = ("Partial", "Qualification", "Different design", "Open")
    summary = "| Fusion coverage | " + " | ".join(str(coverage[c]) for c in categories) + " |"
    if set(coverage) - set(categories) or summary not in body.splitlines():
        errors.append("Fusion coverage summary must match the per-feature evidence classifications.")
    return pin, rows


def upstream_registry(checkout, errors):
    folder = checkout / FEATURES
    registry = folder / "REGISTRY.md"
    if not local_file(checkout, registry):
        raise ValueError("Upstream checkout is missing planning-mds/features/REGISTRY.md.")
    rows = {}
    section = None
    for line in registry.read_text(encoding="utf-8").splitlines():
        region = re.fullmatch(r"<!-- generated:(begin|end) registry:(\w+) -->", line)
        if region:
            section = region[2] if region[1] == "begin" else None
        if not line.startswith("| F") or line.startswith("| Feature ID "):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        identifier = cells[0]
        if not FEATURE_ID.fullmatch(identifier) or len(cells) < 5 or not section:
            errors.append(f"Unrecognized upstream registry row: {line}")
            continue
        paths = [c[1:-2] for c in cells if c.startswith("`") and c.endswith("/`")]
        if len(paths) != 1:
            errors.append(f"{identifier}: expected one upstream feature folder in registry.")
            continue
        status = "Archived" if section == "archived" else cells[2]
        path = f"{FEATURES}/{paths[0]}/README.md"
        if not local_file(checkout, checkout / path):
            errors.append(f"{identifier}: missing upstream README {path}.")
        if identifier in rows:
            errors.append(f"{identifier}: duplicate upstream registry row.")
        rows[identifier] = (status, path)
    if not rows:
        errors.append("No upstream registry rows recognized.")
    return rows


def check(root: Path, upstream: Path | None = None) -> tuple[list[str], str]:
    errors = []
    pin, rows = comparison(root, errors)
    if upstream is not None:
        if not (upstream / ".git").exists():
            raise ValueError("--upstream must point to the root of a local Git checkout.")
        # rev-parse reads repository metadata. No upstream programs, hooks or network operations are used.
        head = subprocess.run(["git", "-C", str(upstream), "rev-parse", "--verify", "HEAD"], check=True,
                              capture_output=True, text=True).stdout.strip()
        if head != pin:
            errors.append(f"Upstream HEAD changed: comparison {pin}, checkout {head}.")
        current = upstream_registry(upstream, errors)
        for identifier in sorted(rows.keys() | current.keys()):
            if identifier not in rows:
                errors.append(f"{identifier}: new upstream feature ({current[identifier][0]}).")
            elif identifier not in current:
                errors.append(f"{identifier}: removed from upstream registry.")
            else:
                old, new = rows[identifier], current[identifier]
                for label, before, after in zip(("status", "README"), old, new):
                    if before != after:
                        errors.append(f"{identifier}: {label} changed from {before} to {after}.")
    scope = "comparison and upstream registry" if upstream is not None else "comparison and local evidence"
    return errors, f"Checked {len(rows)} features in the {scope} at comparison pin {pin}."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, help="Root of an existing local Nebula Git checkout.")
    args = parser.parse_args()
    try:
        errors, summary = check(ROOT, args.upstream)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Comparison check failed: {exc}\n")
    print(summary)
    for error in errors:
        print(error, file=sys.stderr)
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
