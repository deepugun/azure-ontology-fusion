"""Evidence and bitemporal changes for one canonical subject in an authorized submission."""
from __future__ import annotations

from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import Field

from .api_responses import ApprovedFact, ResponseRecord, SlotRecord
from .contracts import Contract
from .pipeline import scoped
from .temporal import EntityHistoryLimit, FactVersion, canonical_json, iso, utc


class EntitySelection(Contract):
    subject: str = Field(min_length=1, max_length=2048, description="Absolute IRI of the canonical fact subject.")
    predicate: str | None = Field(default=None, min_length=1, max_length=2048)
    limit: int = Field(default=100, ge=1, le=200)


class TimelineQuery(EntitySelection):
    known_at: str = Field(max_length=64, description="Include versions recorded through this timezone-aware instant.")
    valid_at: str | None = Field(default=None, max_length=64, description="Optional business-time slice.")


class EntityComparisonQuery(EntitySelection):
    before_valid_at: str = Field(max_length=64)
    before_known_at: str = Field(max_length=64)
    after_valid_at: str = Field(max_length=64)
    after_known_at: str = Field(max_length=64)


class EntityTimeline(ResponseRecord):
    subject: str
    predicate: str | None
    state: Literal["present", "no_data"]
    known_at: str
    valid_at: str | None
    versions: list[ApprovedFact]


class EntityCoordinate(ResponseRecord):
    valid_at: str
    known_at: str


class EntityChange(ResponseRecord):
    slot: SlotRecord
    kind: Literal["added", "removed", "value_changed", "evidence_changed", "ontology_changed"]
    changed_fields: list[Literal["value", "evidence", "ontology_version"]]
    before: ApprovedFact | None
    after: ApprovedFact | None


class EntityChanges(ResponseRecord):
    subject: str
    predicate: str | None
    state: Literal["present", "no_data"]
    before: EntityCoordinate
    after: EntityCoordinate
    before_count: int
    after_count: int
    changes: list[EntityChange]


def _as_known(fact: FactVersion, known_at):
    record = fact.to_dict()
    if fact.recorded_to is not None and fact.recorded_to > known_at:
        record["recorded_to"] = None
    return record


def _at(versions, valid_at, known_at):
    return {item.slot.key: item for item in versions
            if item.valid_from <= valid_at and (item.valid_to is None or valid_at < item.valid_to)
            and item.recorded_from <= known_at and (item.recorded_to is None or known_at < item.recorded_to)}


def _evidence(fact: FactVersion):
    # A different iteration order of the same cited evidence is not a changed source.
    return sorted(canonical_json(asdict(item)) for item in fact.evidence)


def _changes(before, after, before_known, after_known):
    changes = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        fields = []
        if old is None:
            kind = "added"
        elif new is None:
            kind = "removed"
        else:
            if canonical_json(old.value) != canonical_json(new.value):
                fields.append("value")
            if _evidence(old) != _evidence(new):
                fields.append("evidence")
            if old.ontology_version != new.ontology_version:
                fields.append("ontology_version")
            if not fields:
                continue
            kind = {"value": "value_changed", "evidence": "evidence_changed",
                    "ontology_version": "ontology_changed"}[fields[0]]
        changes.append({"slot": (new or old).slot.to_dict(), "kind": kind, "changed_fields": fields,
                        "before": _as_known(old, before_known) if old else None,
                        "after": _as_known(new, after_known) if new else None})
    return changes


def register_entity_history(app: FastAPI, runtime, principal):
    base = "/knowledge/{knowledge_base}/submissions/{submission_id}/entities"

    @app.get(base + "/timeline", operation_id="entity_timeline", response_model=EntityTimeline)
    def entity_timeline(knowledge_base: str, submission_id: str, query: Annotated[TimelineQuery, Query()],
                        p=Depends(principal)):
        """Return recorded versions and their evidence in recording order, up to the historical cutoff."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        known = utc(query.known_at)
        valid = iso(query.valid_at) if query.valid_at is not None else None
        try:
            versions = runtime.pipeline.store.entity_versions(
                scope, query.subject, known_at=iso(known), valid_at=valid, predicate=query.predicate, limit=query.limit)
        except EntityHistoryLimit as exc:
            raise HTTPException(422, str(exc)) from None
        return {"subject": query.subject, "predicate": query.predicate, "known_at": iso(known), "valid_at": valid,
                "state": "present" if versions else "no_data",
                "versions": [_as_known(version, known) for version in versions]}

    @app.get(base + "/changes", operation_id="compare_entity_facts", response_model=EntityChanges)
    def compare_entity_facts(knowledge_base: str, submission_id: str, query: Annotated[EntityComparisonQuery, Query()],
                             p=Depends(principal)):
        """Compare approved values, cited evidence and ontology releases at two explicit pairs of times."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        before_valid, before_known = utc(query.before_valid_at), utc(query.before_known_at)
        after_valid, after_known = utc(query.after_valid_at), utc(query.after_known_at)
        before_date = {"valid_at": iso(before_valid), "known_at": iso(before_known)}
        after_date = {"valid_at": iso(after_valid), "known_at": iso(after_known)}
        try:
            versions = runtime.pipeline.store.entity_versions(
                scope, query.subject, **before_date, compare_with=(after_date["valid_at"], after_date["known_at"]),
                predicate=query.predicate, limit=query.limit)
        except EntityHistoryLimit as exc:
            raise HTTPException(422, str(exc)) from None
        before, after = _at(versions, before_valid, before_known), _at(versions, after_valid, after_known)
        return {"subject": query.subject, "predicate": query.predicate, "state": "present" if versions else "no_data",
                "before": before_date, "after": after_date, "before_count": len(before), "after_count": len(after),
                "changes": _changes(before, after, before_known, after_known)}
