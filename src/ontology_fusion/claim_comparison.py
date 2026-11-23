"""Compare two exact extraction candidates before a reviewer decides which claims to accept."""
from typing import Any, Literal

from rdflib import Literal as RDFLiteral, URIRef, XSD

from fastapi import Depends, HTTPException
from pydantic import Field, model_validator

from .api_responses import SlotRecord
from .contracts import Contract
from .evidence_api import Sha256, _missing_artifact_errors
from .pipeline import fact_from_dict, scoped
from .temporal import canonical_json, iso, utc


class CandidatePin(Contract):
    run_id: Sha256
    candidate_sha256: Sha256


class ClaimComparisonRequest(Contract):
    left: CandidatePin
    right: CandidatePin
    valid_at: str = Field(max_length=64)

    @model_validator(mode="after")
    def distinct_runs(self):
        if self.left.run_id == self.right.run_id:
            raise ValueError("Select two different candidate runs")
        return self


class CandidateClaim(Contract):
    fact_index: int
    document_id: str
    value: Any
    valid_from: str
    valid_to: str | None
    evidence_count: int


class ClaimPair(Contract):
    slot: SlotRecord
    state: Literal["different_values", "same_value", "left_only", "right_only"]
    left: CandidateClaim | None
    right: CandidateClaim | None


class ClaimComparison(Contract):
    valid_at: str
    ontology_sha256: Sha256
    left: CandidatePin
    right: CandidatePin
    claims: list[ClaimPair]


def _select(pipeline, scope, pin, valid):
    try:
        candidate = pipeline.candidate(scope, pin.run_id)
    except _missing_artifact_errors():
        raise HTTPException(404, "Candidate unavailable in the requested submission.") from None
    except (KeyError, TypeError, ValueError):
        raise HTTPException(409, "Candidate integrity check failed.") from None
    if candidate["candidate_sha256"] != pin.candidate_sha256:
        raise HTTPException(409, "Candidate digest changed.")
    if candidate["errors"] or candidate["status"] != "review_required":
        raise HTTPException(422, "Both candidates must have passed staging checks.")
    facts = candidate["facts"]
    if len(facts) > 200 or len(canonical_json(facts).encode()) > 512 * 1024:
        raise HTTPException(422, "Candidate exceeds the comparison budget.")
    selected = {}
    for index, item in enumerate(facts):
        fact = fact_from_dict(item)
        if fact.valid_from > valid or (fact.valid_to is not None and valid >= fact.valid_to):
            continue
        if fact.slot.key in selected:
            raise HTTPException(409, "A selected run has overlapping claims for a slot.")
        claim = CandidateClaim(fact_index=index, document_id=candidate["document_id"], value=fact.value,
                               valid_from=iso(fact.valid_from), valid_to=iso(fact.valid_to) if fact.valid_to else None,
                               evidence_count=len(fact.evidence))
        selected[fact.slot.key] = (fact.slot, claim)
    return candidate["ontology_sha256"], selected


def _same_value(left, right):
    # Preserve the original lexical form for review while comparing supported RDF literal values.
    if (isinstance(left, dict) and isinstance(right, dict) and set(left) == set(right) == {"value", "datatype"}
            and left["datatype"] == right["datatype"] and isinstance(left["value"], str) and isinstance(right["value"], str)
            and left["datatype"] in {str(XSD.decimal), str(XSD.boolean), str(XSD.integer), str(XSD.date)}):
        datatype = URIRef(left["datatype"])
        a, b = (RDFLiteral(v["value"], datatype=datatype, normalize=False) for v in (left, right))
        if not a.ill_typed and not b.ill_typed:
            return a.eq(b)
    return canonical_json(left) == canonical_json(right)


def register_claim_comparison(app, runtime, principal):
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/claim-comparisons",
              operation_id="compare_candidate_claims", response_model=ClaimComparison)
    def compare_candidate_claims(knowledge_base: str, submission_id: str, body: ClaimComparisonRequest,
                                 p=Depends(principal)):
        """Compare simultaneous candidate assertions by full slot identity. Neither run is approved by this read."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        valid = utc(body.valid_at)
        release, left = _select(runtime.pipeline, scope, body.left, valid)
        other_release, right = _select(runtime.pipeline, scope, body.right, valid)
        if release != other_release:
            raise HTTPException(409, "Compare candidates from the same ontology release.")
        pairs = []
        for key in sorted(left.keys() | right.keys()):
            slot = (left.get(key) or right[key])[0]
            a = left[key][1] if key in left else None
            b = right[key][1] if key in right else None
            if a is None or b is None:
                state = "right_only" if a is None else "left_only"
            else:
                state = "same_value" if _same_value(a.value, b.value) else "different_values"
            pairs.append(ClaimPair(slot=slot.to_dict(), state=state, left=a, right=b))
        return ClaimComparison(valid_at=iso(valid), ontology_sha256=release, left=body.left, right=body.right, claims=pairs)
