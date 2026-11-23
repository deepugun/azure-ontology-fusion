"""Score independently labeled ranked evidence exports from Fusion and Nebula offline."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, ValidationError, field_validator, model_validator

from ontology_fusion.contracts import Contract, digest
from ontology_fusion.temporal import iso

Id = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r"^\S+$")]
Ids = Annotated[list[Id], Field(max_length=1024)]


class QueryScope(Contract):
    tenant_id: Id
    knowledge_base: Id
    submission_id: Id
    principal_id: Id
    valid_at: str = Field(max_length=64)
    known_at: str = Field(max_length=64)

    @field_validator("valid_at", "known_at")
    @classmethod
    def canonical_time(cls, value):
        return iso(value)


class Query(Contract):
    query_id: Id
    query: str = Field(min_length=1, max_length=4096, pattern=r"\S")
    scope: QueryScope

    @property
    def key(self):
        return self.query_id, digest(self.scope.model_dump())


class Hit(Contract):
    evidence_id: Id
    citation_ids: Ids


class GoldQuery(Query):
    relevant: list[Hit] = Field(max_length=1024)
    forbidden_evidence_ids: Ids
    forbidden_citation_ids: Ids

    @model_validator(mode="after")
    def labels_are_consistent(self):
        relevant = [hit.evidence_id for hit in self.relevant]
        for ids in (relevant, self.forbidden_evidence_ids, self.forbidden_citation_ids):
            if len(set(ids)) != len(ids):
                raise ValueError("Duplicate independent labels")
        if not (relevant or self.forbidden_evidence_ids or self.forbidden_citation_ids):
            raise ValueError("Each query requires relevance or forbidden labels")
        if set(relevant).intersection(self.forbidden_evidence_ids):
            raise ValueError("Relevant evidence is also labeled forbidden")
        for hit in self.relevant:
            if not hit.citation_ids or len(set(hit.citation_ids)) != len(hit.citation_ids):
                raise ValueError("Relevant evidence requires distinct, nonempty correct citation IDs")
            if set(hit.citation_ids).intersection(self.forbidden_citation_ids):
                raise ValueError("Correct citation is also labeled forbidden")
        return self


class Ranking(Query):
    hits: list[Hit] = Field(max_length=1000)


class Gold(Contract):
    dataset_id: Id
    cases: list[GoldQuery] = Field(min_length=1, max_length=5000)


class Export(Contract):
    dataset_id: Id
    system: Literal["fusion", "nebula"]
    revision: Id
    cases: list[Ranking] = Field(min_length=1, max_length=5000)


def _index(cases):
    result = {case.key: case for case in cases}
    if len(result) != len(cases):
        raise ValueError("Duplicate query ID within the same scope and time coordinates")
    return result


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _score_case(labels, ranking, k):
    correct = {hit.evidence_id: set(hit.citation_ids) for hit in labels.relevant}
    forbidden_evidence = set(labels.forbidden_evidence_ids)
    forbidden_citations = set(labels.forbidden_citation_ids)
    found, seen, cited, correct_pairs = set(), set(), set(), set()
    forbidden_hits = 0
    first = None
    hits = ranking.hits[:k]
    for rank, hit in enumerate(hits, 1):
        evidence_id = hit.evidence_id
        seen.add(evidence_id)
        if evidence_id in correct:
            found.add(evidence_id)
            if first is None:
                first = rank
        refs = set(hit.citation_ids)
        cited.update((evidence_id, ref) for ref in refs)
        correct_pairs.update((evidence_id, ref) for ref in refs.intersection(correct.get(evidence_id, ())))
        if evidence_id in forbidden_evidence or refs.intersection(forbidden_citations):
            forbidden_hits += 1
    reciprocal_rank = None
    if correct:
        reciprocal_rank = 1 / first if first is not None else 0.0
    return {
        "query_id": labels.query_id, "scope_sha256": labels.key[1],
        "ranked_positions": len(hits), "duplicate_positions": len(hits) - len(seen),
        "relevant_labels": len(correct), "retrieved_relevant": len(found),
        "recall_at_k": _ratio(len(found), len(correct)),
        "reciprocal_rank_at_k": reciprocal_rank,
        "cited_recall_at_k": _ratio(len({eid for eid, _ in correct_pairs}), len(correct)),
        "returned_citations": len(cited), "correct_citations": len(correct_pairs),
        "citation_correctness_at_k": _ratio(len(correct_pairs), len(cited)), "forbidden_hits_at_k": forbidden_hits,
        "has_forbidden_labels": bool(forbidden_evidence or forbidden_citations),
    }


def score_retrieval(labels: Gold, fusion: Export, nebula: Export, k: int) -> dict:
    if type(k) is not int or not 1 <= k <= 1000:
        raise ValueError("k must be an integer from 1 through 1000")
    gold = _index(labels.cases)
    systems = {}
    for system, run in (("fusion", fusion), ("nebula", nebula)):
        if run.system != system or run.dataset_id != labels.dataset_id:
            raise ValueError(f"{system} export has the wrong system or dataset identifier")
        rankings = _index(run.cases)
        if rankings.keys() != gold.keys():
            raise ValueError(f"{system} query IDs/scopes differ from independent labels")
        rows = []
        for key, case in gold.items():
            if rankings[key].query != case.query:
                raise ValueError(f"{system} query text differs from independent labels")
            rows.append(_score_case(case, rankings[key], k))
        judged = [r for r in rows if r["relevant_labels"]]
        cited = sum(r["returned_citations"] for r in rows)
        correct = sum(r["correct_citations"] for r in rows)
        systems[system] = {
            "revision": run.revision, "cases": rows, "summary": {
                "queries": len(rows), "queries_with_relevant_labels": len(judged),
                "queries_with_forbidden_labels": sum(r["has_forbidden_labels"] for r in rows),
                "recall_at_k": _ratio(sum(r["recall_at_k"] for r in judged), len(judged)),
                "mrr_at_k": _ratio(sum(r["reciprocal_rank_at_k"] for r in judged), len(judged)),
                "cited_recall_at_k": _ratio(sum(r["cited_recall_at_k"] for r in judged), len(judged)),
                "returned_citations": cited, "correct_citations": correct,
                "citation_correctness_at_k": _ratio(correct, cited),
                "forbidden_hits_at_k": sum(r["forbidden_hits_at_k"] for r in rows),
                "queries_with_forbidden_hits": sum(r["forbidden_hits_at_k"] > 0 for r in rows),
                "duplicate_positions": sum(r["duplicate_positions"] for r in rows),
            }}
    return {"format": "ranked-retrieval-comparison/v1", "dataset_id": labels.dataset_id, "k": k, "systems": systems}


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON object key")
    return obj


def _read(path, model):
    with path.open("rb") as source:
        raw = source.read(16 * 1024 * 1024 + 1)
    if len(raw) > 16 * 1024 * 1024:
        raise ValueError("Each input must fit within 16 MiB")
    try:
        parsed = model.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_keys))
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        raise ValueError(f"{path.name}: {'.'.join(map(str, error['loc']))}: {error['msg']}") from None
    return parsed, sha256(raw).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("labels", "fusion", "nebula", "output"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--k", type=int, required=True)
    args = parser.parse_args()
    try:
        paths = [args.labels, args.fusion, args.nebula]
        if any(args.output.resolve() == path.resolve()
               or (args.output.exists() and args.output.samefile(path)) for path in paths):
            raise ValueError("Report path must differ from all inputs")
        labels, labels_hash = _read(args.labels, Gold)
        fusion, fusion_hash = _read(args.fusion, Export)
        nebula, nebula_hash = _read(args.nebula, Export)
        report = score_retrieval(labels, fusion, nebula, args.k)
        report["input_sha256"] = {"labels": labels_hash, "fusion": fusion_hash, "nebula": nebula_hash}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=args.output.parent) as directory:
            report_path = Path(directory) / "report.json"
            report_path.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            os.replace(report_path, args.output)
    except (OSError, ValueError, RecursionError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
