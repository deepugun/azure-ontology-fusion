"""Rank approved, time-scoped field evidence by lexical match and optional entity proximity."""
import re

from fastapi import Depends, HTTPException
from pydantic import Field
from rdflib import RDF

from .api_responses import ApprovedFact
from .extraction import matches_field
from .contracts import Contract, FieldBinding
from .pipeline import scoped
from .temporal import EntityHistoryLimit, FactVersion, _iri, iso


class EvidenceSearchRequest(Contract):
    query: str = Field(min_length=1, max_length=256)
    valid_at: str = Field(max_length=64)
    known_at: str = Field(max_length=64)
    root_subject: str | None = Field(default=None, min_length=1, max_length=2048,
                                     description="Limit results to this subject and one approved relationship hop.")
    limit: int = Field(default=5, ge=1, le=10)


class EvidenceHit(Contract):
    field: str
    matched_terms: list[str]
    fact: ApprovedFact
    via_relationship: ApprovedFact | None


class EvidenceSearch(Contract):
    valid_at: str
    known_at: str
    serving_ontology_sha256: str
    total_matches: int
    hits: list[EvidenceHit]


def _terms(text):
    # Split profile field names such as eachOccurrenceLimit the same way as a natural-language query.
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    return set(re.findall(r"[^\W_]+", spaced.casefold()))


def _neighbors(root, facts, relationships, entity_types):
    paths = {}
    for edge in sorted(facts, key=lambda f: f.version_id):
        target = edge.slot.object_entity
        binding = relationships.get(edge.slot.predicate)
        if (not target or binding is None or edge.slot.qualifiers or edge.value not in (target, None)
                or (edge.slot.subject, binding.domain) not in entity_types or (target, binding.range) not in entity_types):
            continue
        if edge.slot.subject == root:
            paths.setdefault(target, edge)
        if target == root:
            paths.setdefault(edge.slot.subject, edge)
    return paths


def _match(terms: set[str], binding: FieldBinding, fact: FactVersion):
    labels = _terms(binding.name)
    value = fact.value.get("value") if isinstance(fact.value, dict) else fact.value
    evidence = " ".join(entry.quote for entry in fact.evidence)
    matches = terms & (labels | _terms(str(value)) | _terms(evidence))
    return matches, len(terms & labels)


def approved_evidence_search(runtime, principal, knowledge_base: str, submission_id: str,
                             body: EvidenceSearchRequest) -> EvidenceSearch:
    scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Read")
    terms = _terms(body.query)
    if not 1 <= len(terms) <= 24:
        raise HTTPException(422, "Search requires between 1 and 24 distinct words or numbers.")
    valid, known = iso(body.valid_at), iso(body.known_at)
    bundle = runtime.pipeline.bundle
    fields = {f.predicate: f for f in bundle.profile.fields}
    relationships = {r.predicate: r for r in bundle.profile.relationships}
    if body.root_subject is not None:
        # Apply the same full IRI validation as a stored subject.
        _iri(body.root_subject)
    predicates = {*fields, str(RDF.type)}
    if body.root_subject is not None:
        predicates.update(relationships)
    if len(predicates) > 32:
        raise HTTPException(422, "The serving profile exceeds the bounded predicate search limit.")
    try:
        facts = runtime.pipeline.store.as_of_predicates(scope, valid_at=valid, known_at=known, predicates=predicates)
    except EntityHistoryLimit as exc:
        raise HTTPException(422, str(exc)) from None
    facts = [f for f in facts if f.ontology_version == bundle.profile.version]
    # A release label can be reused. Require approved type assertions for the current field and edge domains.
    entity_types = {(f.slot.subject, f.slot.object_entity) for f in facts if f.slot.predicate == str(RDF.type)
                    and f.slot.object_entity and f.value == f.slot.object_entity and not f.slot.qualifiers}
    paths = _neighbors(body.root_subject, facts, relationships, entity_types) if body.root_subject else {}
    ranked = []
    for fact in facts:
        binding = fields.get(fact.slot.predicate)
        if (binding is None or (fact.slot.subject, binding.domain) not in entity_types
                or not fact.evidence or not matches_field(fact, binding)):
            continue
        edge = paths.get(fact.slot.subject) if fact.slot.subject != body.root_subject else None
        if body.root_subject is not None and fact.slot.subject != body.root_subject and edge is None:
            continue
        matches, label_count = _match(terms, binding, fact)
        if matches:
            rank = (-len(matches), -label_count, edge is not None, fact.slot.key)
            ranked.append((rank, binding, matches, fact, edge))
    ranked.sort(key=lambda result: result[0])
    return EvidenceSearch(valid_at=valid, known_at=known, serving_ontology_sha256=bundle.sha256,
                          total_matches=len(ranked), hits=[
                              EvidenceHit(field=binding.name, matched_terms=sorted(matches), fact=fact.to_dict(),
                                          via_relationship=edge.to_dict() if edge else None)
                              for _, binding, matches, fact, edge in ranked[:body.limit]])


def register_evidence_search(app, runtime, principal):
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/evidence/search",
              operation_id="search_approved_evidence", response_model=EvidenceSearch)
    def search_approved_evidence(knowledge_base: str, submission_id: str, body: EvidenceSearchRequest,
                                 p=Depends(principal)):
        """Search approved fields and return the fact and the edge connecting it to a supplied entity."""
        return approved_evidence_search(runtime, p, knowledge_base, submission_id, body)
