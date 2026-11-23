"""Render caller-proposed edges between citations in the caller's own archived answers."""
from __future__ import annotations

import json
import re
from typing import Annotated, Literal, get_args

from fastapi import Depends, FastAPI, HTTPException
from pydantic import Field

from .contracts import Contract, digest
from .evidence_api import Sha256, _missing_artifact_errors
from .pipeline import scope_prefix, scoped
from .temporal import iso


AnswerId = Annotated[str, Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")]
CitationId = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]
Relation = Literal["may_support", "may_conflict", "may_relate"]
Source = Literal["document", "fabric", "fabric_iq", "foundry_iq", "work_iq", "web_iq", "ontology", "postgres_graph"]


class AnswerCitation(Contract):
    answer_id: AnswerId
    citation_id: CitationId


class ProposedCitationRelation(Contract):
    source: AnswerCitation
    relationship: Relation
    target: AnswerCitation


class ConversationGraphRequest(Contract):
    hypotheses: list[ProposedCitationRelation] = Field(min_length=1, max_length=16)


class ConversationAnswerNode(Contract):
    answer_id: AnswerId
    answer_sha256: Sha256


class ConversationCitationNode(Contract):
    node_id: Sha256
    citation_id: CitationId
    source: Source
    external_live: bool


class ArchivedCitationLink(Contract):
    answer_id: AnswerId
    citation_node_id: Sha256


class ConversationHypothesis(Contract):
    source_node_id: Sha256
    relationship: Relation
    target_node_id: Sha256


class ConversationHypothesisGraph(Contract):
    ontology_sha256: Sha256
    valid_at: str
    known_at: str
    answers: list[ConversationAnswerNode]
    citations: list[ConversationCitationNode]
    verified_citation_links: list[ArchivedCitationLink]
    hypotheses: list[ConversationHypothesis]


def _missing():
    return HTTPException(404, "An answer was not found in your accessible submission.")


def _archive_record(archive, scope, owner, answer_id):
    try:
        data = archive.read(f"{scope_prefix(scope)}/answers/{answer_id}.json")
    except _missing_artifact_errors():
        raise _missing() from None
    if len(data) > 512 * 1024:
        raise HTTPException(422, "Archived answer metadata exceeds the graph read limit.")
    try:
        record = json.loads(data)
        if not isinstance(record, dict):
            raise ValueError
        if (record.get("owner"), record.get("scope_key"), record.get("answer_id")) != (owner, scope.key, answer_id):
            raise _missing()
        checksum = record.pop("metadata_sha256", None)
        if checksum is None:
            raise HTTPException(409, "This answer predates verified citation metadata. Request a new answer.")
        if (checksum != digest(record) or not isinstance(record.get("cited_sources"), dict)
                or not isinstance(record.get("citation_ids"), list)
                or not set(record["cited_sources"].values()) <= set(get_args(Source))
                or not record["cited_sources"].keys() <= set(record["citation_ids"])
                or not all(re.fullmatch(r"[0-9a-f]{64}", record[key]) for key in ("ontology_sha256", "answer_sha256"))
                or iso(record["valid_at"]) != record["valid_at"] or iso(record["known_at"]) != record["known_at"]):
            raise ValueError
    except (KeyError, RecursionError, TypeError, ValueError):
        raise HTTPException(409, "Archived answer metadata failed its integrity check.") from None
    return record


def register_conversation_hypotheses(app: FastAPI, runtime, principal):
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/conversation/hypotheses",
              operation_id="materialize_conversation_hypotheses")
    def materialize(knowledge_base: str, submission_id: str, body: ConversationGraphRequest,
                    p=Depends(principal)) -> ConversationHypothesisGraph:
        """Return temporary hypotheses and verified answer-to-citation links under the caller's current access."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        refs = {(ref.answer_id, ref.citation_id) for edge in body.hypotheses for ref in (edge.source, edge.target)}
        answer_ids = sorted({answer_id for answer_id, _ in refs})
        if len(answer_ids) > 4:
            raise HTTPException(422, "Use at most four answers per graph.")
        records = {key: _archive_record(runtime.pipeline.archive, scope, p.subject_id, key) for key in answer_ids}
        contexts = {(a["ontology_sha256"], a["valid_at"], a["known_at"]) for a in records.values()}
        if len(contexts) != 1:
            raise HTTPException(409, "The selected answers must share one release and both time coordinates.")
        release, valid, known = contexts.pop()
        # The same external citation ID can occur in two answers with different live results.
        # Keep citation nodes answer-specific even when the durable reference strings coincide.
        nodes, links, ids = [], [], {}
        for answer_id, citation_id in sorted(refs):
            source = records[answer_id]["cited_sources"].get(citation_id)
            if source is None:
                raise HTTPException(422, "A referenced citation was not cited in its selected answer.")
            node_id = digest([answer_id, citation_id])
            ids[answer_id, citation_id] = node_id
            nodes.append(ConversationCitationNode(node_id=node_id, citation_id=citation_id, source=source,
                         external_live=source in {"work_iq", "web_iq", "foundry_iq", "fabric_iq"}))
            links.append(ArchivedCitationLink(answer_id=answer_id, citation_node_id=node_id))
        edges = set()
        for edge in body.hypotheses:
            start = ids[edge.source.answer_id, edge.source.citation_id]
            end = ids[edge.target.answer_id, edge.target.citation_id]
            proposed = (start, edge.relationship, end)
            if start == end or proposed in edges:
                raise HTTPException(422, "Use distinct directed hypotheses with different source and target citations.")
            edges.add(proposed)
        return ConversationHypothesisGraph(
            ontology_sha256=release, valid_at=valid, known_at=known,
            answers=[ConversationAnswerNode(answer_id=k, answer_sha256=records[k]["answer_sha256"]) for k in answer_ids],
            citations=nodes, verified_citation_links=links,
            hypotheses=[ConversationHypothesis(source_node_id=start, relationship=rel, target_node_id=end)
                        for start, rel, end in sorted(edges)],
        )
