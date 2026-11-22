"""Run the pinned Open Ontologies CLI and Lean checker in private local scratch space."""
from __future__ import annotations

import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import sys
import subprocess
import time

VERSION = "2.1.0"
# Arguments are internal protocol constants. Only two input files and one local
# certificate destination are ever used by this application.
COMMANDS = {
    ("status",), ("validate", "candidate.ttl"), ("lint", "candidate.ttl"),
    ("load", "baseline.ttl"), ("load", "candidate.ttl"), ("plan", "candidate.ttl"),
    ("reason", "--profile", "rdfs", "--certificate", "proof"),
}
MAX_STDOUT = 8 * 1024 * 1024


def _binary(name: str) -> Path:
    directory = os.environ.get("OPEN_ONTOLOGIES_BIN_DIR")
    found = shutil.which(name, path=directory or os.environ.get("PATH", os.defpath))
    if not found:
        raise ValueError(f"Install the Open Ontologies {VERSION} tools to use {name}")
    return Path(found).resolve()


def run_engine(binary: str, args: list[str], cwd: Path, *, timeout: int = 60) -> str:
    """Run a fixed local operation with isolated engine state and bounded output."""
    if binary not in {"open-ontologies", "oo-cert"} or not args:
        raise ValueError("Unsupported Open Ontologies tool")
    if binary == "open-ontologies" and tuple(args) not in COMMANDS:
        raise ValueError("Unsupported Open Ontologies operation")
    cwd = cwd.resolve()
    program = _binary(binary)
    if binary == "oo-cert":
        if len(args) != 2:
            raise ValueError("oo-cert requires local assertion and derivation files")
        for arg, name in zip(args, ("asserted.tsv", "derivations.tsv"), strict=True):
            witness = (cwd / arg).resolve()
            if not witness.is_relative_to(cwd) or witness.name != name:
                raise ValueError("oo-cert inputs must be witness files in private scratch space")
    env = {
        "RAYON_NUM_THREADS": "2", "TOKIO_WORKER_THREADS": "2",
        "HOME": str(cwd), "TMPDIR": str(cwd), "PATH": os.defpath,
        "LANG": "C.UTF-8", "OPEN_ONTOLOGIES_STORAGE_MODE": "persistent",
    }
    if binary == "open-ontologies":
        if args[0] == "plan":
            env["OO_CERT"] = str(_binary("oo-cert"))
        args = ["--no-connect", "--data-dir", str(cwd / "store"), *args]

    # No daemon connections, inherited credentials, shell, or inherited stdin.
    with subprocess.Popen([str(program), *args], cwd=cwd, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          start_new_session=True) as proc:
        assert proc.stdout is not None
        deadline = time.monotonic() + timeout
        output = bytearray()
        try:
            if sys.platform.startswith("linux"):
                import resource
                # Kernel-enforced ceilings apply to the worker and its children.
                # Keeping these outside preexec_fn avoids a fork-time callback
                # in the threaded HTTP and MCP servers.
                for kind, bound in ((resource.RLIMIT_AS, 4 * 1024**3), (resource.RLIMIT_FSIZE, 64 * 1024**2),
                                    (resource.RLIMIT_CPU, timeout + 1), (resource.RLIMIT_CORE, 0)):
                    _, hard = resource.prlimit(proc.pid, kind)
                    cap = bound if hard == resource.RLIM_INFINITY else min(bound, hard)
                    resource.prlimit(proc.pid, kind, (cap, cap))
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise ValueError(f"{binary} timed out")
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > MAX_STDOUT:
                        raise ValueError(f"{binary} exceeded its output budget")
            if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise ValueError(f"{binary} rejected the requested operation")
        except subprocess.TimeoutExpired:
            raise ValueError(f"{binary} timed out") from None
        finally:
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    return output.decode("utf-8")


def verify_engine_version(cwd: Path) -> str:
    status = json.loads(run_engine("open-ontologies", ["status"], cwd))
    if status.get("version") != VERSION:
        raise ValueError(f"Open Ontologies {VERSION} is required")
    return VERSION
