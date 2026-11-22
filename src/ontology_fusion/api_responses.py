"""Wire representations for the HTTP API, including previously archived JSON records."""

from typing import Any, Literal

from pydantic import ConfigDict, with_config
from typing_extensions import NotRequired, TypedDict

from .contracts import FieldBinding, RelationBinding


@with_config(ConfigDict(extra="allow"))
class ResponseRecord(TypedDict):
    """Keep additional producer fields and preserve the absence of optional keys."""


class HealthResponse(ResponseRecord):
    status: str
    mode: Literal["local_replay", "azure"]
    version: str


class OntologyDescription(ResponseRecord):
    version: str
    sha256: str
    fields: list[FieldBinding]
    relationships: list[RelationBinding]


class DemoContext(ResponseRecord):
    submission_id: str
    run_id: str
    fabric_snapshot_key: str


class ContextResponse(ResponseRecord):
    mode: Literal["local_replay", "azure"]
    knowledge_bases: list[str]
    postgres_graph: bool
    ontology: OntologyDescription
    demo: NotRequired[DemoContext]


class FactScope(ResponseRecord):
    tenant_id: str
    knowledge_base_id: str
    submission_id: str


class SlotRecord(ResponseRecord):
    subject: str
    predicate: str
    qualifiers: NotRequired[dict[str, Any]]
    object_entity: NotRequired[str | None]


class EvidenceRecord(ResponseRecord):
    source_id: str
    locator: str
    quote: str
    sha256: str
    source_kind: NotRequired[str]


class CandidateFact(ResponseRecord):
    slot: SlotRecord
    value: Any
    valid_from: str
    valid_to: NotRequired[str | None]
    evidence: list[EvidenceRecord]
    ontology_version: str


class CandidateResponse(ResponseRecord):
    run_id: str
    scope: FactScope
    document_id: str
    ontology_sha256: str
    ontology_version: str
    source_sha256: str
    markdown_sha256: str
    fields_key: str
    markdown_key: str
    facts: list[CandidateFact]
    expected_revisions: list[int]
    errors: list[str]
    status: Literal["blocked", "review_required"]
    candidate_sha256: str
    feedback_id: NotRequired[str | None]
    fabric_snapshot_key: NotRequired[str]


class ReviewReceipt(ResponseRecord):
    run_id: str
    status: Literal["committed", "rejected"]
    fact_count: NotRequired[int]
    version_ids: NotRequired[list[str]]


class FeedbackReceipt(ResponseRecord):
    feedback_id: str
    status: Literal["received", "review_required"]
    queue: Literal["ontology_review", "knowledge_review"]


class ApprovedFact(CandidateFact):
    version_id: str
    scope: FactScope
    recorded_from: str
    recorded_to: str | None
    revision: int
    derived_from: str | None


class FactQueryResponse(ResponseRecord):
    ontology: OntologyDescription
    valid_at: str
    known_at: str
    facts: list[ApprovedFact]


class GraphExportReceipt(ResponseRecord):
    history_key: str
    snapshot_key: str
    snapshot_triples: int
    fact_versions: int
