"""Explicit contracts shared by extraction, review, retrieval and delivery."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


def digest(value: Any) -> str:
    data = value if isinstance(value, bytes) else json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()


def identifier(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", value):
        raise ValueError("identifier must be 1..128 safe ASCII characters")
    return value


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Principal(Contract):
    tenant_id: str
    subject_id: str
    roles: frozenset[str]
    knowledge_bases: frozenset[str]

    def require(self, role: str, knowledge_base: str) -> None:
        if role not in self.roles or knowledge_base not in self.knowledge_bases:
            raise PermissionError("principal lacks required role or knowledge-base access")


class FieldBinding(Contract):
    name: str = Field(pattern=r"^[a-z][A-Za-z0-9_]*$")
    predicate: str
    domain: str
    datatype: Literal["string", "decimal", "integer", "boolean", "date"]
    description: str = Field(min_length=5)
    required: bool = False
    qualifiers: dict[str, str] = Field(default_factory=dict)


class RelationBinding(Contract):
    predicate: str
    domain: str
    range: str


class ExtractionProfile(Contract):
    version: str
    namespace: str
    identity_field: str
    fields: list[FieldBinding] = Field(min_length=1)
    relationships: list[RelationBinding] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_fields(self):
        names = [f.name for f in self.fields]
        if len(set(names)) != len(names) or self.identity_field not in names:
            raise ValueError("unique fields and a declared identity field are required")
        return self


class FieldObservation(Contract):
    # Decimal is represented as a lexical string to avoid IEEE-754 money loss.
    value: str | None
    quote: str | None
    start: int | None
    end: int | None


class Extraction(Contract):
    document_id: str
    source_sha256: str
    markdown_sha256: str
    ontology_sha256: str
    fields: dict[str, FieldObservation]
    errors: list[str] = Field(default_factory=list)


class SourceEvidence(Contract):
    source_id: str
    locator: str
    quote: str
    sha256: str


class ConceptProposal(Contract):
    iri: str
    kind: Literal["Class", "DatatypeProperty", "ObjectProperty"]
    label: str
    definition: str
    domain: str | None = None
    range: str | None = None
    evidence: list[SourceEvidence] = Field(min_length=1)

    @field_validator("iri")
    @classmethod
    def absolute_iri(cls, value):
        if not value.startswith(("https://", "urn:")):
            raise ValueError("absolute HTTPS or URN ontology IRI required")
        return value


class ReviewRecord(Contract):
    candidate_sha256: str
    decision: Literal["approve", "reject"]
    rationale: str = Field(min_length=10, max_length=4000)


class OntologyReviewRecord(ReviewRecord):
    change_review_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class Citation(Contract):
    id: str
    source: Literal["document", "fabric", "fabric_iq", "foundry_iq", "work_iq", "web_iq", "ontology", "postgres_graph"]
    title: str
    text: str
    locator: str
    ontology_predicates: list[str] = Field(default_factory=list)
    recorded_at: str | None = None
    external_live: bool = False


class SourceStatus(Contract):
    source: str
    status: Literal["available", "not_configured", "forbidden", "failed", "no_results", "not_requested"]
    detail: str


class GraphQuery(Contract):
    """An outgoing traversal of approved relationships at the clocks of the chat request."""

    start_iri: str = Field(min_length=1, max_length=2048)
    predicates: list[Annotated[str, Field(min_length=1, max_length=2048)]] = Field(min_length=1, max_length=32)
    max_depth: int = Field(default=1, strict=True, ge=1, le=3)


class ChatRequest(Contract):
    knowledge_base: str
    submission_id: str
    question: str = Field(min_length=1, max_length=6000)
    valid_at: str
    known_at: str
    fabric_snapshot_keys: list[str] = Field(default_factory=list, max_length=5)
    include_work_iq: bool = False
    include_fabric_iq: bool = False
    include_foundry_iq: bool = False
    graph_query: GraphQuery | None = None
    # Separate public query prevents silently sending internal user questions to the web.
    public_web_query: str | None = Field(default=None, max_length=1000)


class ChatAnswer(Contract):
    answer_id: str
    text: str
    ontology_version: str
    ontology_sha256: str
    valid_at: str
    known_at: str
    citations: list[Citation]
    sources: list[SourceStatus]
    mode: Literal["local_evidence", "azure_openai"]


class FeedbackRequest(Contract):
    knowledge_base: str
    submission_id: str
    answer_id: str
    category: Literal["wrong_fact", "missing_fact", "ontology_gap", "retrieval_gap", "helpful"]
    comment: str = Field(min_length=3, max_length=4000)
    proposed_value: str | None = Field(default=None, max_length=2000)
    command_id: str
