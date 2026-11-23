"""Evaluate one hypothetical GL minimum against approved, time-scoped facts."""
from __future__ import annotations

from decimal import Decimal
import re
from typing import Literal

from fastapi import Depends, FastAPI
from pydantic import Field
from rdflib import XSD

from .api_responses import ApprovedFact
from .contracts import Contract, digest
from .pipeline import scoped
from .temporal import FactVersion, iso


class MinimumLimitRequest(Contract):
    valid_at: str
    known_at: str
    minimum_usd: str = Field(
        pattern=r"^(0|[1-9][0-9]{0,14})(\.[0-9]{1,2})?$", max_length=18,
        description="Caller-supplied hypothetical USD minimum in plain decimal notation.",
    )


class MinimumLimitRule(Contract):
    rule_id: Literal["gl-each-occurrence-minimum"] = "gl-each-occurrence-minimum"
    version: Literal[2] = 2
    authority: Literal["caller_what_if"] = "caller_what_if"
    operator: Literal["greater_than_or_equal"] = "greater_than_or_equal"
    policy_predicate: Literal["https://example.org/insurance/PolicyNumber"] = "https://example.org/insurance/PolicyNumber"
    relationship_predicate: Literal["https://example.org/insurance/HasCoverage"] = "https://example.org/insurance/HasCoverage"
    coverage_predicate: Literal["https://example.org/insurance/CoverageType"] = "https://example.org/insurance/CoverageType"
    limit_predicate: Literal["https://example.org/insurance/EachOccurrenceLimit"] = "https://example.org/insurance/EachOccurrenceLimit"
    currency_predicate: Literal["https://example.org/insurance/Currency"] = "https://example.org/insurance/Currency"
    coverage_type: Literal["General Liability"] = "General Liability"
    currency: Literal["USD"] = "USD"
    basis: Literal["each-occurrence"] = "each-occurrence"
    minimum_usd: str


Outcome = Literal["meets_minimum", "below_minimum", "abstained"]


class MinimumLimitAssessment(Contract):
    outcome: Outcome
    reason: str
    valid_at: str
    known_at: str
    rule: MinimumLimitRule
    rule_sha256: str
    basis_sha256: str
    serving_ontology_sha256: str
    observed_usd: str | None
    inputs: list[ApprovedFact]


def _compare(inputs: dict[str, FactVersion], rule: MinimumLimitRule, release: str) -> tuple[Outcome, str, str | None]:
    limit = inputs[rule.limit_predicate]
    coverage = inputs[rule.coverage_predicate]
    currency = inputs[rule.currency_predicate]
    policy = inputs[rule.policy_predicate]
    edge = inputs[rule.relationship_predicate]
    if coverage.slot.subject != limit.slot.subject or currency.slot.subject != limit.slot.subject:
        return "abstained", "different_coverage_subjects", None
    if any(f.ontology_version != release for f in inputs.values()):
        return "abstained", "ontology_version_mismatch", None
    if any(not f.evidence for f in inputs.values()):
        return "abstained", "missing_evidence", None
    if (any(f.slot.object_entity is not None for f in (policy, limit, coverage, currency))
            or any(f.slot.qualifiers for f in (policy, edge, coverage, currency))):
        return "abstained", "unsupported_slot", None
    if (not isinstance(policy.value, dict) or policy.value.get("datatype") != str(XSD.string)
            or not isinstance(policy.value.get("value"), str) or not policy.value["value"].strip()):
        return "abstained", "unsupported_policy_identity", None
    if (policy.slot.subject == coverage.slot.subject or edge.slot.subject != policy.slot.subject
            or edge.slot.object_entity != coverage.slot.subject or edge.value not in (None, coverage.slot.subject)):
        return "abstained", "policy_coverage_binding_mismatch", None
    if coverage.value != {"datatype": str(XSD.string), "value": rule.coverage_type}:
        return "abstained", "unsupported_coverage_type", None
    if (currency.value != {"datatype": str(XSD.string), "value": rule.currency}
            or limit.slot.qualifiers != {"currency": rule.currency, "basis": rule.basis}):
        return "abstained", "unit_or_basis_mismatch", None
    raw = limit.value.get("value") if isinstance(limit.value, dict) and limit.value.get("datatype") == str(XSD.decimal) else None
    if (not isinstance(raw, str) or len(raw) > 40
            or not re.fullmatch(r"\+?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", raw)
            or raw.partition(".")[2][2:].strip("0")):
        return "abstained", "unsupported_monetary_value", None
    amount = Decimal(raw)
    if amount >= Decimal(rule.minimum_usd):
        return "meets_minimum", "approved_limit_at_or_above_threshold", format(amount, ".2f")
    return "below_minimum", "approved_limit_below_threshold", format(amount, ".2f")


def register_guideline_assessment(app: FastAPI, runtime, principal) -> None:
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/assessments/gl-minimum-limit",
              operation_id="assess_gl_minimum_limit", response_model=MinimumLimitAssessment)
    def assess(knowledge_base: str, submission_id: str, body: MinimumLimitRequest, p=Depends(principal)):
        """Compare the approved GL occurrence limit with a hypothetical minimum at both requested times."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        valid, known = iso(body.valid_at), iso(body.known_at)
        rule = MinimumLimitRule(minimum_usd=format(Decimal(body.minimum_usd), ".2f"))
        predicates = (rule.policy_predicate, rule.relationship_predicate, rule.coverage_predicate,
                      rule.currency_predicate, rule.limit_predicate)
        matches = runtime.pipeline.store.as_of_predicates(
            scope, valid_at=valid, known_at=known, predicates=predicates,
        )
        selected = {fact.slot.predicate: fact for fact in matches}
        bundle = runtime.pipeline.bundle
        amount = None
        if len(matches) != len(selected):
            outcome, reason = "abstained", "ambiguous_approved_facts"
            # A bounded receipt can identify the full ambiguous set by digest.
            shown = []
        elif len(selected) != len(predicates):
            outcome, reason = "abstained", "missing_approved_facts"
            shown = matches
        else:
            outcome, reason, amount = _compare(selected, rule, bundle.profile.version)
            shown = [selected[key] for key in predicates]
        rule_sha = digest(rule.model_dump())
        basis_sha = digest({"scope_key": scope.key, "valid_at": valid, "known_at": known,
                            "rule_sha256": rule_sha, "serving_ontology_sha256": bundle.sha256,
                            "fact_version_ids": sorted(fact.version_id for fact in matches)})
        return {"outcome": outcome, "reason": reason, "valid_at": valid, "known_at": known,
                "rule": rule, "rule_sha256": rule_sha, "basis_sha256": basis_sha,
                "serving_ontology_sha256": bundle.sha256, "observed_usd": amount,
                "inputs": [fact.to_dict() for fact in shown]}
