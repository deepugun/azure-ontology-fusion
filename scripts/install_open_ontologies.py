"""Install verified Open Ontologies release binaries for GNU/Linux x86_64."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
from tempfile import TemporaryDirectory
from urllib.request import urlopen


VERSION = "v2.1.0"
RELEASE = f"https://github.com/fabio-rovai/open-ontologies/releases/download/{VERSION}"
# Digests of the upstream Linux release assets, cross-checked with SHASUMS.txt.
BINARIES = {
    "open-ontologies": "ead03c7148a66ea0fe01cbdaa289d47361c2a4d54619a60f805a72a2c57e81bb",
    "oo-cert": "68223b4db193783a52bd2810a66ce2ad3a3780f963a5ef84753564c051e3e532",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, required=True, help="Install into PREFIX/bin and PREFIX/share/licenses")
    prefix = parser.parse_args().prefix.resolve()
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("The pinned executables require x86_64 GNU/Linux")
    bin_dir = prefix / "bin"
    license_dir = prefix / "share/licenses/open-ontologies"
    source_license = Path(__file__).resolve().parents[1] / "third_party/open-ontologies"
    bin_dir.mkdir(parents=True, exist_ok=True)
    license_dir.mkdir(parents=True, exist_ok=True)
    # Stage both tools before replacing either installed executable.
    with TemporaryDirectory(dir=bin_dir) as temp:
        for name, expected in BINARIES.items():
            staged = Path(temp) / name
            with urlopen(f"{RELEASE}/{name}-x86_64-unknown-linux-gnu", timeout=120) as response:
                with staged.open("wb") as output:
                    shutil.copyfileobj(response, output)
            with staged.open("rb") as downloaded:
                if hashlib.file_digest(downloaded, "sha256").hexdigest() != expected:
                    raise SystemExit(f"SHA-256 mismatch for {name} {VERSION}")
            staged.chmod(0o755)
        for filename in ("LICENSE", "NOTICE"):
            shutil.copyfile(source_license / filename, license_dir / filename)
            (license_dir / filename).chmod(0o644)
        for name in BINARIES:
            os.replace(Path(temp) / name, bin_dir / name)
    print(f"Installed Open Ontologies {VERSION} and oo-cert in {bin_dir}")


if __name__ == "__main__":
    main()
