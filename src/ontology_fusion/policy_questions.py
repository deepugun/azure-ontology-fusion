"""Stateless, deterministic questions about one policy's approved facts."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException
from pydantic import Field
from rdflib import XSD

from .api_responses import EvidenceRecord, FactScope, SlotRecord
from .contracts import Contract, FieldBinding
from .extraction import validate_lexical
from .operational_api import FactTimes
from .pipeline import scoped
from .temporal import EntityHistoryLimit, FactVersion, iso


class PolicyQuestion(FactTimes):
    question: str = Field(min_length=1, max_length=256, examples=["What is the each occurrence limit?"])
    policy_number: str | None = Field(default=None, min_length=1, max_length=128)


class PolicyValue(Contract):
    value: str
    datatype: str


class PolicyCitation(Contract):
    role: Literal["identity", "relationship", "answer"]
    version_id: str
    revision: int
    ontology_version: str = Field(description="Ontology version recorded on this canonical fact.")
    slot: SlotRecord
    valid_from: str
    valid_to: str | None
    recorded_from: str
    source: EvidenceRecord


class PolicyAnswer(Contract):
    state: Literal["answered", "missing_evidence", "ambiguous", "unsupported"]
    answer: str
    scope: FactScope
    valid_at: str
    known_at: str
    ontology_version: str = Field(description="Version of the serving application profile used to interpret the question.")
    ontology_sha256: str = Field(description="SHA-256 of the serving ontology bundle. Fact versions record a version label.")
    policy_number: str | None = None
    field: str | None = None
    value: PolicyValue | None = None
    qualifiers: dict[str, str] = Field(default_factory=dict)
    choices: list[str] = Field(default_factory=list)
    citations: list[PolicyCitation] = Field(default_factory=list)


# Bind English meanings to the supported insurance vocabulary by full IRI. A new
# release may rename a profile field without changing its meaning.
INSURANCE = "https://example.org/insurance/"


@dataclass(frozen=True)
class Topic:
    predicate: str
    domain: str
    datatype: str
    relationship: str | None
    label: str
    aliases: tuple[str, ...] = ()
    limit_basis: str | None = None

    def matches(self, field: FieldBinding) -> bool:
        qualifiers = {"basis": self.limit_basis, "currency": "USD"} if self.limit_basis else {}
        return (field.domain, field.datatype, field.qualifiers) == (self.domain, self.datatype, qualifiers)


POLICY = INSURANCE + "Policy"
COVERAGE = INSURANCE + "Coverage"
HAS_COVERAGE = INSURANCE + "HasCoverage"
IDENTITY = Topic(INSURANCE + "PolicyNumber", POLICY, "string", None, "policy number")
OCCURRENCE = Topic(INSURANCE + "EachOccurrenceLimit", COVERAGE, "decimal", HAS_COVERAGE,
                   "each occurrence limit", ("per occurrence limit",), limit_basis="each-occurrence")
AGGREGATE = Topic(INSURANCE + "GeneralAggregateLimit", COVERAGE, "decimal", HAS_COVERAGE,
                  "general aggregate limit", ("aggregate limit",), limit_basis="general-aggregate")
TOPICS = (
    IDENTITY, OCCURRENCE, AGGREGATE,
    Topic(INSURANCE + "LegalName", INSURANCE + "Party", "string", INSURANCE + "HasInsured",
          "named insured", ("who is the named insured", "who is insured")),
    Topic(INSURANCE + "CoverageType", COVERAGE, "string", HAS_COVERAGE, "coverage type",
          ("type of coverage", "what type of coverage does this policy have")),
    Topic(INSURANCE + "EffectiveDate", POLICY, "date", None, "effective date",
          ("policy effective date", "when does the policy start", "when does this policy start")),
    Topic(INSURANCE + "ExpiryDate", POLICY, "date", None, "expiry date",
          ("expiration date", "policy expiry date", "when does the policy expire", "when does this policy expire")),
    Topic(INSURANCE + "Currency", COVERAGE, "string", HAS_COVERAGE, "currency", ("limit currency",)),
)


def _question_key(text: str) -> str:
    words = " ".join(text.casefold().strip().rstrip("?.").replace("-", " ").split())
    for prefix in ("what is the ", "what was the ", "what is ", "what's the ", "how much is the "):
        if words.startswith(prefix):
            return words[len(prefix):]
    return words


def _typed(fact: FactVersion, binding: FieldBinding) -> bool:
    if (fact.slot.object_entity is not None or fact.slot.qualifiers != binding.qualifiers
            or not isinstance(fact.value, dict) or fact.value.get("datatype") != str(XSD[binding.datatype])):
        return False
    value = fact.value.get("value")
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        validate_lexical(value, binding.datatype)
    except ValueError:
        return False
    return True


def _cite(role: str, fact: FactVersion) -> PolicyCitation:
    # Each canonical version has at least one verified source. Report the first
    # supporting span, including its original locator and immutable source hash.
    return PolicyCitation(role=role, version_id=fact.version_id, revision=fact.revision,
                          ontology_version=fact.ontology_version, slot=fact.slot.to_dict(),
                          valid_from=iso(fact.valid_from), valid_to=iso(fact.valid_to) if fact.valid_to else None,
                          recorded_from=iso(fact.recorded_from), source=asdict(fact.evidence[0]))


def register_policy_questions(app: FastAPI, runtime, principal):
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/policy-questions",
              operation_id="ask_policy_question")
    def ask_policy_question(knowledge_base: str, submission_id: str, body: PolicyQuestion,
                            p=Depends(principal)) -> PolicyAnswer:
        """Answer one supported insurance field from approved facts at both supplied times."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        bundle = runtime.pipeline.bundle
        valid, known = iso(body.valid_at), iso(body.known_at)
        context = dict(scope=asdict(scope), valid_at=valid, known_at=known,
                       ontology_version=bundle.profile.version, ontology_sha256=bundle.sha256)

        def result(state, answer, **details):
            return PolicyAnswer(state=state, answer=answer, **context, **details)

        fields = {f.predicate: f for f in bundle.profile.fields}
        links = {(r.domain, r.predicate, r.range) for r in bundle.profile.relationships}
        supported = {t: fields[t.predicate] for t in TOPICS if t.predicate in fields
                     and t.matches(fields[t.predicate])
                     and (not t.relationship or (POLICY, t.relationship, t.domain) in links)}
        identity = supported.get(IDENTITY)
        if not identity or identity.name != bundle.profile.identity_field:
            return result("unsupported", "This release has no supported policy identity mapping.")

        key = _question_key(body.question)
        limit_choices = [t.label for t in (OCCURRENCE, AGGREGATE) if t in supported]
        if key in ("limit", "policy limit", "coverage limit") and limit_choices:
            return result("ambiguous", "Specify the limit basis.", choices=limit_choices)
        topic = next((t for t in supported if key in (t.label, *t.aliases)), None)
        if topic is None:
            return result("unsupported", "Ask about one of the supported policy fields.", choices=[t.label for t in supported])

        binding = supported[topic]
        context["field"] = binding.name
        predicates = {identity.predicate, binding.predicate}
        if topic.relationship:
            predicates.add(topic.relationship)
        try:
            facts = runtime.pipeline.store.as_of_predicates(scope, valid_at=valid, known_at=known,
                                                            predicates=sorted(predicates))
        except EntityHistoryLimit:
            raise HTTPException(422, "This policy question exceeds the canonical lookup limit.") from None
        roots = [f for f in facts if f.slot.predicate == identity.predicate and _typed(f, identity)
                 and (body.policy_number is None or f.value["value"] == body.policy_number)]
        if not roots:
            return result("missing_evidence", "No matching approved policy identity was present at these times.")
        if len(roots) != 1:
            return result("ambiguous", "More than one approved policy matches. A unique policy identity is required.")
        root = roots[0]
        incompatible = "An approved fact was recorded under a different ontology version. Its meaning needs review."
        if root.ontology_version != bundle.profile.version:
            return result("unsupported", incompatible)
        context["policy_number"] = root.value["value"]
        subject = root.slot.subject
        path = []
        if topic != IDENTITY:
            path.append(_cite("identity", root))
        if topic.relationship:
            edges = [f for f in facts if f.slot.subject == subject and f.slot.predicate == topic.relationship
                     and f.slot.object_entity is not None]
            if not edges:
                return result("missing_evidence", "The approved policy has no matching relationship at these times.")
            if len(edges) != 1:
                return result("ambiguous", "The policy has multiple matching relationships at these times.")
            edge = edges[0]
            if edge.ontology_version != bundle.profile.version or edge.slot.qualifiers:
                return result("unsupported", "The approved relationship has an unsupported ontology version or qualifiers.")
            subject = edge.slot.object_entity
            path.append(_cite("relationship", edge))

        matches = [f for f in facts if f.slot.subject == subject and f.slot.predicate == binding.predicate]
        if len(matches) > 1:
            return result("ambiguous", "Multiple approved fact slots match this field at these times.")
        if matches and matches[0].ontology_version != bundle.profile.version:
            return result("unsupported", incompatible)
        if not matches or not _typed(matches[0], binding):
            return result("missing_evidence", "No approved value matches this field's datatype and qualifiers at these times.")

        fact = matches[0]
        value = PolicyValue(value=fact.value["value"], datatype=fact.value["datatype"])
        unit = binding.qualifiers.get("currency")
        display = f"{unit} {value.value}" if unit else value.value
        return result("answered", f"The approved {topic.label} is {display}.", value=value,
                      qualifiers=binding.qualifiers, citations=[*path, _cite("answer", fact)])
