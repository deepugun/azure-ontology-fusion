"""Check ordered RDF inference witnesses against the reviewed ontology and rule table."""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from rdflib import BNode, Graph, RDF, RDFS, URIRef
from rdflib.compare import to_canonical_graph

from .contracts import digest
from .ontology import parse_ttl
from .rdfs_reasoning import MAX_MATCHES, MAX_TRIPLES, RULE_TABLE, Resource, derive, terms

FILES = ("assertions.jsonl", "derivations.jsonl")
MAX_FILE_BYTES = 8 * 1024 * 1024


def _read(path: Path, limit: int = MAX_FILE_BYTES) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Missing or invalid certificate file: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Certificate file exceeds the size budget")
    return data


def _candidate(source: str) -> Graph:
    graph = parse_ttl(source)
    if not 0 < len(graph) <= MAX_TRIPLES:
        raise ValueError("Certificate requires 1 to 10000 asserted triples")
    # RDFLib canonicalizes blank node labels across parses. Bound ambiguous
    # blank-node permutations before running its canonical labeling search.
    signatures = defaultdict(list)
    for triple in graph:
        for position, value in enumerate(triple):
            if isinstance(value, BNode):
                signature = tuple("_" if isinstance(term, BNode) else term.n3() for term in triple)
                signatures[value].append((position, signature))
    if not signatures:
        return graph
    partitions = Counter(tuple(sorted(rows)) for rows in signatures.values())
    work = len(graph)
    for size in partitions.values():
        for factor in range(2, size + 1):
            work *= factor
            if work > MAX_MATCHES:
                raise ValueError("RDFS blank-node canonicalization exceeds its symmetry budget")
    return to_canonical_graph(graph)


def _encode(rows) -> bytes:
    data = bytearray()
    for row in rows:
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode() + b"\n"
        if len(data) + len(line) > MAX_FILE_BYTES:
            raise ValueError("Certificate file exceeds the size budget")
        data.extend(line)
    return bytes(data)


def _conclusion(rule, left, right):
    """Check the rule and its slot bindings independently of the forward chainer."""
    entity, prop, value = left
    base, axiom, target = right
    if not isinstance(target, Resource):
        raise ValueError("RDFS witness schema target must be a resource")
    if rule == "subclass" and prop == axiom == RDFS.subClassOf and value == base:
        return entity, prop, target
    if rule == "subproperty" and prop == axiom == RDFS.subPropertyOf and value == base:
        return entity, prop, target
    if rule == "type" and prop == RDF.type and axiom == RDFS.subClassOf and value == base:
        return entity, RDF.type, target
    if rule == "property-value" and prop == base and axiom == RDFS.subPropertyOf and isinstance(target, URIRef):
        return entity, target, value
    if rule == "domain" and prop == base and axiom == RDFS.domain:
        return entity, RDF.type, target
    if rule == "range" and prop == base and axiom == RDFS.range and isinstance(value, Resource):
        return value, RDF.type, target
    raise ValueError("RDFS witness premises do not satisfy the named rule")


def _require_complete(graph: Graph):
    # Check closure directly over the final graph, in schema-first order. A
    # valid prefix of a longer proof is sound but fails this completeness check.
    checks = 0
    for axiom, rule in ((RDFS.subClassOf, "subclass"), (RDFS.subPropertyOf, "subproperty"),
                        (RDFS.subClassOf, "type"), (RDFS.subPropertyOf, "property-value"),
                        (RDFS.domain, "domain"), (RDFS.range, "range")):
        for base, target in graph.subject_objects(axiom):
            if not isinstance(target, Resource):
                continue
            if rule in ("subclass", "subproperty"):
                pattern = (None, axiom, base)
            elif rule == "type":
                pattern = (None, RDF.type, base)
            elif isinstance(base, URIRef) and (rule != "property-value" or isinstance(target, URIRef)):
                pattern = (None, base, None)
            else:
                continue
            for fact in graph.triples(pattern):
                checks += 1
                if checks > MAX_MATCHES:
                    raise ValueError("RDFS completeness check exceeds the rule-match budget")
                if rule == "range" and not isinstance(fact[2], Resource):
                    continue
                if _conclusion(rule, fact, (base, axiom, target)) not in graph:
                    raise ValueError("Certificate is incomplete for the RDFS rule table")


def _verify(graph: Graph, source: str, assertions: bytes, steps: bytes) -> dict:
    known = sorted(graph, key=terms)
    if assertions != _encode(terms(triple) for triple in known):
        raise ValueError("Witness assertions differ from the candidate ontology")
    result = Graph()
    for triple in known:
        result.add(triple)
    for raw in steps.splitlines():
        row = json.loads(raw)
        if (not isinstance(row, dict) or set(row) != {"rule", "premises", "conclusion"}
                or not isinstance(row["premises"], list) or len(row["premises"]) != 2):
            raise ValueError("Invalid RDFS witness record")
        if any(type(i) is not int or not 0 <= i < len(known) for i in row["premises"]):
            raise ValueError("RDFS witness premise must reference an earlier triple")
        left, right = (known[i] for i in row["premises"])
        conclusion = _conclusion(row["rule"], left, right)
        if row["conclusion"] != list(terms(conclusion)) or conclusion in result:
            raise ValueError("Invalid or duplicate RDFS witness conclusion")
        if len(known) >= MAX_TRIPLES:
            raise ValueError("RDFS closure exceeds the triple budget")
        known.append(conclusion)
        result.add(conclusion)
    _require_complete(result)
    return {"format": "ontology-fusion-rdfs-witness/1", "rule_table": RULE_TABLE,
            "source_sha256": sha256(source.encode()).hexdigest(),
            "files": {FILES[0]: sha256(assertions).hexdigest(), FILES[1]: sha256(steps).hexdigest()},
            "asserted": len(graph), "derivations": len(result) - len(graph), "verified": True}


def write_certificate(candidate_ttl: str, output: Path) -> dict:
    """Create a checked witness directory and publish all files together."""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.is_symlink() or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        raise ValueError("Certificate output must be a new or empty directory")
    graph = _candidate(candidate_ttl)
    _, inputs, proof = derive(graph)
    assertions = _encode(terms(triple) for triple in inputs)
    steps = _encode({"rule": step.rule, "premises": [step.left, step.right], "conclusion": terms(step.conclusion)}
                    for step in proof)
    report = _verify(graph, candidate_ttl, assertions, steps)
    with TemporaryDirectory(dir=output.parent) as temp:
        publish = Path(temp) / "certificate"
        publish.mkdir()
        (publish / FILES[0]).write_bytes(assertions)
        (publish / FILES[1]).write_bytes(steps)
        (publish / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        publish.rename(output)
    return report


def verify_certificate(candidate_ttl: str, output: Path) -> dict:
    """Check source identity, artifact hashes, each derivation and closure."""
    output = Path(output)
    if output.is_symlink() or not output.is_dir():
        raise ValueError("Supply the certificate directory")
    manifest = json.loads(_read(output / "manifest.json", 32768))
    if not isinstance(manifest, dict) or manifest.get("format") != "ontology-fusion-rdfs-witness/1":
        raise ValueError("Unsupported RDFS witness format. Generate a new review.")
    if manifest.get("source_sha256") != sha256(candidate_ttl.encode()).hexdigest():
        raise ValueError("Certificate belongs to a different candidate")
    report = _verify(_candidate(candidate_ttl), candidate_ttl, *(_read(output / name) for name in FILES))
    if digest(report) != digest(manifest):
        raise ValueError("Certificate files or manifest have changed")
    return report
