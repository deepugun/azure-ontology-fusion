"""Score reviewed synthetic questions through the deployed APIM chat contract."""
from __future__ import annotations

import re
from typing import Annotated
from urllib.parse import urlsplit

import httpx
from pydantic import Field, field_validator

from .contracts import ChatAnswer, Contract, identifier
from .evaluation import EvaluationResult
from .temporal import utc


class GatewayCase(Contract):
    case_id: str = Field(pattern=r"^GW-[0-9]{3}$")
    question: str = Field(min_length=1, max_length=6000)
    valid_at: str
    known_at: str
    answer_variants: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(min_length=1, max_length=8)
    unexpected_variants: list[Annotated[str, Field(min_length=1, max_length=300)]] = Field(default_factory=list, max_length=8)
    expected_predicate: str = Field(min_length=1, max_length=2048)
    expected_quote: str = Field(min_length=1, max_length=2000)

    @field_validator("answer_variants", "unexpected_variants")
    @classmethod
    def meaningful_variants(cls, values):
        if any(not value.strip() for value in values):
            raise ValueError("Blank answer variant")
        return values

    @field_validator("valid_at", "known_at")
    @classmethod
    def validate_clock(cls, value):
        utc(value)
        return value


class GatewayDataset(Contract):
    knowledge_base: str
    submission_id: str
    ontology_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    cases: list[GatewayCase] = Field(min_length=1, max_length=25)

    @field_validator("knowledge_base", "submission_id")
    @classmethod
    def validate_scope(cls, value):
        return identifier(value)

    @field_validator("cases")
    @classmethod
    def unique_cases(cls, cases):
        if len({case.case_id for case in cases}) != len(cases):
            raise ValueError("Duplicate gateway case ID")
        return cases


def gateway_url(url: str) -> str:
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.query or parts.fragment
            or parts.path.rstrip("/") != "/ontology-fusion/v1"):
        raise ValueError("Expected the HTTPS APIM REST base URL")
    return url.rstrip("/") + "/"


def _mentions(claim: str, value: str) -> bool:
    return re.search(r"(?<!\w)" + re.escape(value) + r"(?!\w)", claim, re.IGNORECASE) is not None


def _score(answer: ChatAnswer, case: GatewayCase, release: str) -> str:
    if answer.mode != "azure_openai" or answer.ontology_sha256 != release:
        return "model mode or release mismatch"
    if utc(answer.valid_at) != utc(case.valid_at) or utc(answer.known_at) != utc(case.known_at):
        return "business or recorded time mismatch"
    available_ids = {citation.id for citation in answer.citations}
    referenced = set(re.findall(r"\[([^\[\]\n]+)\]", answer.text))
    if not referenced or not referenced <= available_ids or len(available_ids) != len(answer.citations):
        return "unresolved or ambiguous citation IDs"
    matching = {c.id for c in answer.citations if c.source == "document" and not c.external_live
                and c.locator and case.expected_predicate in c.ontology_predicates
                and case.expected_quote == c.text.partition("Evidence: ")[2].rpartition(". Fact ontology version:")[0]}
    if not matching:
        return "expected document evidence missing"
    if any(_mentions(re.sub(r"\[[^\]]+\]", "", answer.text), value) for value in case.unexpected_variants):
        return "unexpected answer variant present"
    for sentence in answer.text.split("\n\n"):
        if not any(f"[{citation_id}]" in sentence for citation_id in matching):
            continue
        claim = re.sub(r"\[[^\]]+\]", "", sentence)
        if any(_mentions(claim, value) for value in case.answer_variants):
            return "pass"
    return "expected value and supporting citation missing from the same claim"


def evaluate_gateway(client: httpx.Client, dataset: GatewayDataset) -> list[EvaluationResult]:
    """Use the normal read and chat operations. Redirects are disabled by the caller."""
    results = []
    release = client.get(f"ontology/{dataset.knowledge_base}")
    release.raise_for_status()
    if release.json().get("sha256") != dataset.ontology_sha256:
        return [EvaluationResult("GW-RELEASE", "release", False, "serving release differs from reviewed dataset")]
    for case in dataset.cases:
        try:
            response = client.post("chat", json={"knowledge_base": dataset.knowledge_base,
                "submission_id": dataset.submission_id, "question": case.question,
                "valid_at": case.valid_at, "known_at": case.known_at})
            response.raise_for_status()
            reason = _score(ChatAnswer.model_validate(response.json()), case, dataset.ontology_sha256)
        except httpx.HTTPStatusError as exc:
            reason = f"HTTP {exc.response.status_code}"
        except (ValueError, httpx.HTTPError) as exc:
            reason = type(exc).__name__
        results.append(EvaluationResult(case.case_id, "grounded_answer", reason == "pass", reason))
    return results
