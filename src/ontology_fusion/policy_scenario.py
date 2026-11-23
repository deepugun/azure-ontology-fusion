"""Read-only GL each-occurrence limit scenario against a pinned steward guideline."""
from decimal import Decimal, localcontext
from typing import Literal

from fastapi import Depends
from pydantic import Field

from .contracts import Contract
from .guideline_assessment import Outcome
from .guideline_catalog import GuidelineTimes, Sha256, assess_catalog_guideline


class LimitScenarioRequest(GuidelineTimes):
    assumed_each_occurrence_usd: str = Field(
        pattern=r"^(0|[1-9][0-9]{0,14})(\.[0-9]{1,2})?$", max_length=18,
        description="Hypothetical each-occurrence limit in USD, in plain decimal notation.",
    )


class ObservedLimitBaseline(Contract):
    outcome: Outcome
    reason: str
    observed_usd: str | None
    fact_version_ids: list[str] = Field(description="Approved inputs returned by the baseline assessment at both times.")


class HypotheticalLimit(Contract):
    assumed_each_occurrence_usd: str
    outcome: Outcome
    change_from_baseline_usd: str | None = Field(description="Assumed amount minus the observed approved amount.")


class LimitScenarioResult(Contract):
    kind: Literal["hypothetical"] = "hypothetical"
    valid_at: str
    known_at: str
    guideline_sha256: Sha256
    minimum_usd: str
    serving_ontology_sha256: Sha256
    baseline: ObservedLimitBaseline
    hypothetical: HypotheticalLimit


def register_policy_scenario(app, runtime, principal):
    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/scenarios/gl-guidelines/{guideline_sha256}",
              operation_id="simulate_gl_occurrence_limit", response_model=LimitScenarioResult,
              summary="Compare an assumed occurrence limit with a steward-approved guideline")
    def simulate(knowledge_base: str, submission_id: str, guideline_sha256: Sha256,
                 body: LimitScenarioRequest, p=Depends(principal)):
        """A reader substitutes one hypothetical USD amount after assessing the approved baseline at both times."""
        actual = assess_catalog_guideline(runtime, p, knowledge_base, submission_id, guideline_sha256, body)
        baseline = ObservedLimitBaseline(
            outcome=actual.outcome, reason=actual.reason, observed_usd=actual.observed_usd,
            fact_version_ids=[fact["version_id"] for fact in actual.inputs],
        )
        assumed = Decimal(body.assumed_each_occurrence_usd)
        outcome = "abstained"
        change = None
        if actual.outcome != "abstained" and actual.observed_usd is not None:
            outcome = "meets_minimum" if assumed >= Decimal(actual.rule.minimum_usd) else "below_minimum"
            # The baseline permits decimal lexemes up to 40 characters. Retain cents across the full range.
            with localcontext() as ctx:
                ctx.prec = 48
                change = format(assumed - Decimal(actual.observed_usd), ".2f")
        hypothetical = HypotheticalLimit(assumed_each_occurrence_usd=format(assumed, ".2f"),
                                         outcome=outcome, change_from_baseline_usd=change)
        return LimitScenarioResult(
            valid_at=actual.valid_at, known_at=actual.known_at, guideline_sha256=guideline_sha256,
            minimum_usd=actual.rule.minimum_usd, serving_ontology_sha256=actual.serving_ontology_sha256,
            baseline=baseline, hypothetical=hypothetical,
        )
