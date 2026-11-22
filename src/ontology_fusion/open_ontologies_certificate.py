"""Bind a native RDFS proof to a candidate ontology and verify it with Lean oo-cert."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from rdflib import Graph
from rdflib.compare import isomorphic

from .ontology import canonical_ttl, parse_ttl
from .open_ontologies_engine import VERSION, run_engine, verify_engine_version


FILES = ("asserted.tsv", "derivations.tsv", "scope.tsv", "asserted.sha256")
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_TRIPLES = 10_000


def _read(path: Path, limit: int = MAX_FILE_BYTES) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or invalid certificate file: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Certificate file exceeds the size budget")
    return data


def _generate(candidate_ttl: str, work: Path) -> tuple[Graph, Path]:
    graph = parse_ttl(candidate_ttl)
    if not 0 < len(graph) <= MAX_TRIPLES:
        raise ValueError("Certificate requires 1 to 10000 asserted triples")
    # Fix relative IRI resolution and blank-node spelling before handing the
    # exact candidate graph to another parser in a different directory.
    (work / "candidate.ttl").write_text(canonical_ttl(graph), encoding="utf-8")
    verify_engine_version(work)
    loaded = json.loads(run_engine("open-ontologies", ["load", "candidate.ttl"], work))
    if loaded.get("ok") is not True or loaded.get("triples_loaded") != len(graph):
        raise ValueError("Open Ontologies did not load the complete candidate graph")
    reason = json.loads(run_engine("open-ontologies", ["reason", "--profile", "rdfs", "--certificate", "proof"], work))
    if (reason.get("profile_used") != "rdfs" or reason.get("fixpoint_reached") is not True
            or reason.get("certificate", {}).get("asserted") != len(graph)):
        raise ValueError("RDFS inference did not certify the complete candidate graph")
    return graph, work / "proof"


def _graphs(proof: Path) -> tuple[Graph, Graph]:
    rows = _read(proof / "asserted.tsv").decode().splitlines()
    asserted = [row.split("\t") for row in rows]
    derivations = _read(proof / "derivations.tsv").decode().splitlines()
    if len(rows) + len(derivations) > MAX_TRIPLES:
        raise ValueError("RDFS proof exceeds the triple budget")
    derived = [row.split("\t")[1:4] for row in derivations]
    if any(len(row) != 3 for row in asserted + derived):
        raise ValueError("Malformed certificate triple")
    lines = [" ".join(row) + " ." for row in asserted]
    inferred = [" ".join(row) + " ." for row in derived]
    # Parse the whole closure together so blank nodes shared by asserted and
    # derived triples retain their identity.
    return (Graph().parse(data="\n".join(lines), format="nt"),
            Graph().parse(data="\n".join(lines + inferred), format="nt"))


def _check(graph: Graph, candidate_ttl: str, work: Path, proof: Path) -> dict:
    asserted, closure = _graphs(proof)
    if not isomorphic(asserted, graph):
        raise ValueError("Witness assertions differ from the candidate ontology")
    files = {name: sha256(_read(proof / name)).hexdigest() for name in FILES}
    if _read(proof / "asserted.sha256").decode().strip() != files["asserted.tsv"]:
        raise ValueError("Witness assertion digest differs from its file")
    result = json.loads(run_engine("oo-cert", [str(proof / "asserted.tsv"), str(proof / "derivations.tsv")], work))
    if (result.get("ok") is not True or result.get("theorem") != "OOCert.certificate_sound"
            or result.get("asserted") != len(graph) or result.get("derivations") != len(closure) - len(asserted)):
        raise ValueError("Independent RDFS certificate check failed")
    return {"format": "ontology-fusion-rdfs-certificate/1", "profile": "rdfs", "engine_version": VERSION,
            "source_sha256": sha256(candidate_ttl.encode()).hexdigest(), "files": files,
            "asserted": result["asserted"], "derivations": result["derivations"],
            "theorem": result["theorem"], "verified": True}


def write_certificate(candidate_ttl: str, output: Path) -> dict:
    """Create and atomically publish a checked proof into a new or empty directory."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("Certificate output must be a new or empty directory")
    with TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp).resolve()
        graph, proof = _generate(candidate_ttl, work)
        report = _check(graph, candidate_ttl, work, proof)
        published = work / "publish"
        published.mkdir()
        for name in FILES:
            (published / name).write_bytes(_read(proof / name))
        (published / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        published.rename(output)
    return report


def verify_certificate(candidate_ttl: str, output: Path) -> dict:
    """Recheck stored bytes, their source, the native closure, and each proof step."""
    output = Path(output)
    if output.is_symlink() or not output.is_dir():
        raise ValueError("Supply the certificate directory")
    manifest = json.loads(_read(output / "manifest.json", 32768))
    if manifest.get("source_sha256") != sha256(candidate_ttl.encode()).hexdigest():
        raise ValueError("Certificate belongs to a different candidate")
    with TemporaryDirectory() as temp:
        work = Path(temp)
        # Verify a private copy so concurrent artifact changes cannot substitute
        # different witness bytes between digest checks and checker execution.
        proof = work / "received"
        proof.mkdir()
        for name in FILES:
            (proof / name).write_bytes(_read(output / name))
        graph, expected = _generate(candidate_ttl, work)
        report = _check(graph, candidate_ttl, work, proof)
        if report != manifest:
            raise ValueError("Certificate files or manifest have changed")
        if (_read(proof / "scope.tsv") != _read(expected / "scope.tsv")
                or not isomorphic(_graphs(proof)[1], _graphs(expected)[1])):
            raise ValueError("Certificate differs from the complete native RDFS closure")
    return report
