"""Offline F0068 fixture experiment. Run with python -m verification.nebula.run_heat."""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
import json
from math import exp, fsum, isfinite
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rdflib import RDF

from ontology_fusion.contracts import Principal, ReviewRecord, digest
from ontology_fusion.document_visibility import scoped
from ontology_fusion.evidence_search import _match, _terms
from ontology_fusion.extraction import matches_field
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import iso


ROOT = Path(__file__).resolve().parents[2]
KB, SUBMISSION = "insurance", "submission-001"
TENANT = "11111111-1111-4111-8111-111111111111"
READER = "22222222-2222-4222-8222-222222222222"
STEWARD = "33333333-3333-4333-8333-333333333333"
DENIED = "44444444-4444-4444-8444-444444444444"
EARLY, LATE = "2026-11-10T00:00:00Z", "2026-11-20T00:00:00Z"
MARCH, AUGUST = "2026-03-01T00:00:00Z", "2026-08-01T00:00:00Z"
K, TIME, TOLERANCE, MAX_STEPS = 3, 1.0, 1e-12, 32
MAX_NODES, MAX_EDGES = 64, 128

# Frozen fixture judgments. The expected value checks that the correct historical
# version was ranked, even when the field name stayed the same after correction.
CASES = (
    ("insured", "named insured Cedar Bridge", AUGUST, EARLY, "legalName", "Cedar Bridge Manufacturing LLC"),
    ("expiration", "policy expiry date", AUGUST, EARLY, "expiryDate", "2027-01-01"),
    ("aggregate", "total general aggregate limit", AUGUST, LATE, "generalAggregateLimit", "4000000"),
    ("occurrence-before", "each occurrence limit", AUGUST, EARLY, "eachOccurrenceLimit", "2000000"),
    ("occurrence-after", "each occurrence limit", AUGUST, LATE, "eachOccurrenceLimit", "3000000"),
    ("pre-effective", "each occurrence limit", MARCH, LATE, "eachOccurrenceLimit", "2000000"),
    ("indirect", "What kind of protection does the Cedar Bridge policy provide?", AUGUST, LATE, "coverageType", "General Liability"),
    ("unrelated", "earthquake deductible", AUGUST, LATE, None, None),
)


def principal(oid):
    return Principal(tenant_id=TENANT, subject_id=oid, knowledge_bases={KB}, roles={"Knowledge.Read"})


@contextmanager
def fixture():
    with TemporaryDirectory() as name:
        data = Path(name)
        policy = {"version": 1, "submissions": [{"tenant_id": TENANT, "knowledge_base": KB, "submission_id": SUBMISSION,
                  "submission_readers": [READER, STEWARD], "documents": {SUBMISSION: [READER, STEWARD]}}]}
        acl = data / "access.json"
        acl.write_text(json.dumps(policy))
        settings = {"FUSION_DOCUMENT_ACCESS_FILE": str(acl), "FUSION_ONTOLOGY_DIR": str(ROOT / "ontology/baseline"),
                    "FUSION_RECOVERY_PASSES": "0"}
        with patch.dict(os.environ, settings):
            runtime = create_runtime(ROOT, data / "local", live=False)
            pipe = runtime.pipeline
            steward = principal(STEWARD).model_copy(update={"roles": frozenset({"Knowledge.Ingest", "Fact.Approver", "Knowledge.Read"})})
            try:
                source = (ROOT / "examples/submission/submission.md").read_bytes()
                initial = pipe.stage(steward, KB, SUBMISSION, SUBMISSION, source, "text/markdown")
                def approve(candidate, clock):
                    pipe.clock = lambda: clock
                    pipe.approve(steward, KB, SUBMISSION, candidate["run_id"], ReviewRecord(
                        candidate_sha256=candidate["candidate_sha256"], decision="approve", rationale="Verify the controlled retrieval fixture."))
                approve(initial, "2026-11-01T00:00:00Z")
                quote = "Endorsement E-01 increases the each occurrence limit to $3,000,000 USD effective 2026-07-01."
                correction = pipe.stage_correction(steward, KB, SUBMISSION, initial["run_id"], "eachOccurrenceLimit",
                                                    "3000000", quote, "2026-07-01T00:00:00Z")
                approve(correction, "2026-11-15T00:00:00Z")
                yield runtime, digest(source)
            finally:
                pipe.store.close()


@dataclass
class Partition:
    candidates: dict
    neighbors: dict
    sha256: str
    business_edges: int


def partition(runtime, user, valid, known):
    # Mixed evidence requires complete submission visibility. Resolve it on every
    # query before reading facts, computing term frequencies, or connecting nodes.
    scope = scoped(user, KB, SUBMISSION, "Knowledge.Read")
    profile = runtime.pipeline.bundle.profile
    fields = {f.predicate: f for f in profile.fields}
    links = {r.predicate: r for r in profile.relationships}
    facts = runtime.pipeline.store.as_of_predicates(scope, valid_at=valid, known_at=known,
                                                    predicates=fields.keys() | links.keys() | {str(RDF.type)})
    facts = [f for f in facts if f.ontology_version == profile.version and f.evidence]
    types = {(f.slot.subject, f.slot.object_entity) for f in facts if f.slot.predicate == str(RDF.type)
             and f.slot.object_entity and f.value == f.slot.object_entity and not f.slot.qualifiers}
    candidates, adjacency, business = {}, defaultdict(set), []
    for fact in facts:
        s, p, o = fact.slot.subject, fact.slot.predicate, fact.slot.object_entity
        binding, relation = fields.get(p), links.get(p)
        if binding and (s, binding.domain) in types and matches_field(fact, binding):
            left, right = ("fact", fact.version_id), ("entity", s)
            candidates[left] = (binding, fact)
        elif (relation and (s, relation.domain) in types and (o, relation.range) in types
              and fact.value in (None, o) and not fact.slot.qualifiers):
            left, right = ("entity", s), ("entity", o)
            business.append(fact.version_id)
        else:
            continue
        adjacency[left].add(right)
        adjacency[right].add(left)
    neighbors = {key: sorted(targets) for key, targets in sorted(adjacency.items())}
    if len(neighbors) > MAX_NODES or sum(map(len, neighbors.values())) > MAX_EDGES * 2:
        raise ValueError("Authorized fixture graph exceeds the experiment budget")
    manifest = {"scope": scope.key, "principal": user.subject_id, "valid": iso(valid), "known": iso(known),
                "ontology": runtime.pipeline.bundle.sha256, "version_ids": sorted(f.version_id for f in facts),
                "adjacency": list(neighbors.items())}
    return Partition(candidates, neighbors, digest(manifest), len(business))


def heat(neighbors, seeds):
    """Poisson expansion of exp(t(P-I)) on a sparse, column-stochastic random walk."""
    if len(neighbors) > MAX_NODES or sum(map(len, neighbors.values())) > MAX_EDGES * 2:
        raise ValueError("Diffusion graph exceeds its work budget")
    if (not seeds.keys() <= neighbors.keys() or any(not isfinite(v) or v < 0 for v in seeds.values())
            or any(target not in neighbors for targets in neighbors.values() for target in targets)):
        raise ValueError("Invalid diffusion seeds or adjacency")
    neighbors = {key: sorted(neighbors[key]) for key in sorted(neighbors)}
    total = fsum(seeds.values())
    if total == 0:
        return {}, {"steps": 0, "tail_bound": 0.0, "mass_error": 0.0, "edge_updates": 0}
    walk = {key: seeds.get(key, 0.0) / total for key in neighbors}
    weight = exp(-TIME)
    scores = {key: weight * mass for key, mass in walk.items()}
    steps, updates = 0, 0
    # After term n, bound the nonnegative omitted Poisson series by a geometric tail.
    while True:
        next_weight = weight * TIME / (steps + 1)
        tail = next_weight / (1 - TIME / (steps + 2))
        if tail <= TOLERANCE:
            break
        if steps >= MAX_STEPS:
            raise ValueError("Heat series did not converge within its step budget")
        moved = dict.fromkeys(neighbors, 0.0)
        for node, targets in neighbors.items():
            if not targets:
                moved[node] += walk[node]
            else:
                share = walk[node] / len(targets)
                for target in targets:
                    moved[target] += share
                updates += len(targets)
        steps, weight, walk = steps + 1, next_weight, moved
        for key in scores:
            scores[key] += weight * walk[key]
    error = abs(fsum(scores.values()) - 1)
    if error > tail + 1e-14 or min(scores.values()) < 0:
        raise ValueError("Diffusion failed the probability mass check")
    return scores, {"steps": steps, "tail_bound": tail, "mass_error": error, "edge_updates": updates}


def measure(rank, labels, candidates):
    selected = rank[:K]
    first = next((i for i, node in enumerate(selected, 1) if node in labels), None)
    return {"top_fields": [candidates[key][0].name for key in selected],
            "recall_at_3": len(labels.intersection(selected)) / len(labels) if labels else None,
            "reciprocal_rank_at_3": (1 / first if first else 0.0) if labels else None}


def experiment():
    cases = []
    with fixture() as (runtime, source_sha):
        try:
            partition(runtime, principal(DENIED), AUGUST, LATE)
        except PermissionError:
            pass
        else:
            raise AssertionError("Document grant exclusion failed")
        for case_id, query, valid, known, field, value in CASES:
            data = partition(runtime, principal(READER), valid, known)
            terms = _terms(query)
            if not 1 <= len(terms) <= 24:
                raise ValueError("Query term budget exceeded")
            scores = {}
            for node, (binding, fact) in data.candidates.items():
                matches, labels = _match(terms, binding, fact)
                scores[node] = len(matches) * (len(terms) + 1) + labels
            # Equal scores use the same canonical slot key as first-party lexical search.
            def ranked(values):
                return sorted((node for node in data.candidates if values.get(node, 0) > 0),
                              key=lambda node: (-values[node], data.candidates[node][1].slot.key))
            diffusion, numerical = heat(data.neighbors, scores)
            relevant = {node for node, (binding, fact) in data.candidates.items()
                        if binding.name == field and fact.value["value"] == value}
            if field and len(relevant) != 1:
                raise ValueError("Fixture labels did not identify exactly one historical evidence version")
            if not field and (ranked(scores) or ranked(diffusion)):
                raise ValueError("An unrelated query returned unsupported hits")
            cases.append({"case": case_id, "query": query, "expected_field": field, "expected_value": value,
                          "valid_at": iso(valid), "known_at": iso(known), "partition_sha256": data.sha256,
                          "candidates": len(scores), "nodes": len(data.neighbors), "approved_relationships": data.business_edges,
                          "adjacency_entries": sum(map(len, data.neighbors.values())), "term_scored_facts": len(scores),
                          "lexical": measure(ranked(scores), relevant, data.candidates),
                          "heat": measure(ranked(diffusion), relevant, data.candidates), "numerical": numerical})
        summary = {}
        for system in ("lexical", "heat"):
            answered = [row[system] for row in cases if row["expected_field"]]
            summary[system] = {metric: fsum(row[metric] for row in answered) / len(answered)
                               for metric in ("recall_at_3", "reciprocal_rank_at_3")}
        return {"experiment": "authorized-fixture-heat-v1", "source_sha256": source_sha,
                "ontology_sha256": runtime.pipeline.bundle.sha256, "k": K, "diffusion_time": TIME,
                "tolerance": TOLERANCE, "max_steps": MAX_STEPS, "node_cap": MAX_NODES, "undirected_edge_cap": MAX_EDGES,
                "denied_reader_result": "denied_before_fact_lookup", "relevance_cases": len(answered),
                "unrelated_controls": len(cases) - len(answered), "summary": summary, "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Write reproducible synthetic results to a JSON file.")
    args = parser.parse_args()
    result = json.dumps(experiment(), indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    else:
        print(result, end="")
