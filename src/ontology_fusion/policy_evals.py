"""Offline HTTP checks of policy questions, rule decisions, entity history and source verification."""
from contextlib import closing
import json
from pathlib import Path
import re

from fastapi.testclient import TestClient

from .api import create_app
from .api_evals import AFTER, AUGUST, BEFORE, ENDORSEMENT, PREDICATE, QUESTION, evaluation_directory
from .contracts import digest
from .demo import run_demo
from .runtime import create_runtime
from .evaluation import EvaluationResult
from .temporal import iso


BASE = "/knowledge/insurance/submissions/submission-001"
MINIMUM = "2500000"
DOCUMENT_ID = "submission-001"


def _case(case_id, category, response, check, expected):
    try:
        ok = response.status_code == 200 and check(response.json())
    except (ValueError, TypeError, KeyError, IndexError):
        ok = False
    return EvaluationResult(case_id, category, bool(ok), f"HTTP {response.status_code}. Expected {expected}.")


def _document_source(markdown, quote):
    start = markdown.index(quote)
    return {"source_kind": "document", "source_id": DOCUMENT_ID, "quote": quote,
            "locator": f"markdown:char:{start}-{start + len(quote)}", "sha256": digest(markdown.encode())}


def _policy_answer(body, amount, source, coords, release):
    citations = body["citations"]
    return (body["state"] == "answered" and body["field"] == "eachOccurrenceLimit"
            and body["value"]["value"] == amount and re.findall(r"USD (\d+)\b", body["answer"]) == [amount]
            and body["qualifiers"] == {"currency": "USD", "basis": "each-occurrence"}
            and [c["role"] for c in citations] == ["identity", "relationship", "answer"]
            and citations[-1]["slot"]["predicate"] == PREDICATE and citations[-1]["source"] == source
            and all(c["version_id"] and c["recorded_from"] <= iso(coords["known_at"]) for c in citations)
            and body["ontology_sha256"] == release and all(body[k] == iso(v) for k, v in coords.items()))


def _rule(body, outcome, amount, source, coords, release, subject, policy_number):
    inputs = {v["slot"]["predicate"]: v for v in body["inputs"]}
    policy = inputs["https://example.org/insurance/PolicyNumber"]
    edge = inputs["https://example.org/insurance/HasCoverage"]
    limit = inputs[PREDICATE]
    return (body["outcome"] == outcome and body["observed_usd"] == amount + ".00"
            and body["rule"]["minimum_usd"] == MINIMUM + ".00" and body["rule"]["version"] == 2
            and body["rule"]["operator"] == "greater_than_or_equal" and body["rule"]["authority"] == "caller_what_if"
            and body["rule_sha256"] == digest(body["rule"]) and body["serving_ontology_sha256"] == release
            and len(inputs) == len(body["inputs"]) and limit["value"]["value"] == amount and source in limit["evidence"]
            and bool(policy["version_id"] and edge["version_id"] and policy["evidence"] and edge["evidence"])
            and policy["value"]["value"] == policy_number and policy["slot"]["subject"] == edge["slot"]["subject"]
            and edge["slot"]["object_entity"] == limit["slot"]["subject"] == subject
            and all(body[k] == iso(v) for k, v in coords.items()))


def run_policy_evals(project: Path) -> list[EvaluationResult]:
    sample = project / "examples/submission"
    markdown = (sample / "submission.md").read_bytes().decode("utf-8")
    fields = json.loads((sample / "expected-fields.json").read_text())
    field = fields["eachOccurrenceLimit"]
    initial, endorsed = _document_source(markdown, field["quote"]), _document_source(markdown, ENDORSEMENT)
    with evaluation_directory(project) as output:
        report = run_demo(project, output)
        runtime = create_runtime(project, output)
        with closing(runtime.pipeline.store), TestClient(create_app(runtime), raise_server_exceptions=False) as client:
            return _score_operations(client, report, markdown, field, initial, endorsed, fields["policyNumber"]["value"])


def _score_operations(client, report, markdown, field, initial, endorsed, policy_number):
    results = []
    review = BASE + "/reviews/" + report["run_id"]
    response = client.get(review)
    response.raise_for_status()
    candidate = response.json()
    index, fact = next((i, f) for i, f in enumerate(candidate["facts"]) if f["slot"]["predicate"] == PREDICATE)
    subject = fact["slot"]["subject"]
    question, assessment = BASE + "/policy-questions", BASE + "/assessments/gl-minimum-limit"
    for label, valid, known, amount, source, outcome in (
        ("before-review", AUGUST, BEFORE, field["value"], initial, "below_minimum"),
        ("after-review", AUGUST, AFTER, "3000000", endorsed, "meets_minimum"),
        ("before-effective", "2026-03-01T00:00:00Z", AFTER, field["value"], initial, "below_minimum"),
    ):
        coords = {"valid_at": valid, "known_at": known}
        answer = client.post(question, json={**coords, "question": QUESTION})
        results.append(_case(f"policy-{label}", "policy-question", answer,
                             lambda b: _policy_answer(b, amount, source, coords, report["ontology_sha256"]),
                             f"USD {amount} with the fixture citation at valid={valid}, known={known}"))
        rule = client.post(assessment, json={**coords, "minimum_usd": MINIMUM})
        results.append(_case(f"rule-{label}", "rule-assessment", rule,
                             lambda b: _rule(b, outcome, amount, source, coords, report["ontology_sha256"], subject, policy_number),
                             f"{outcome} for a USD {MINIMUM} minimum with the cited limit"))
    empty = {"valid_at": AUGUST, "known_at": "2026-10-01T00:00:00Z"}
    results.append(_case("policy-no-evidence", "abstention", client.post(question, json={**empty, "question": QUESTION}),
                         lambda b: b["state"] == "missing_evidence" and b["value"] is None and b["citations"] == [],
                         "no policy value or citations before approval"))
    results.append(_case("rule-no-evidence", "abstention", client.post(assessment, json={**empty, "minimum_usd": MINIMUM}),
                         lambda b: b["outcome"] == "abstained" and b["reason"] == "missing_approved_facts"
                         and b["observed_usd"] is None and b["inputs"] == [], "abstention without rule inputs"))

    start = markdown.index(initial["quote"])
    end = start + len(initial["quote"])
    left, right = max(0, start - 8), min(len(markdown), end + 8)
    pin = candidate["candidate_sha256"]
    evidence = f"{review}/evidence/{index}/0"
    results.append(_case("policy-source-window", "source-verification",
                         client.get(evidence, params={"candidate_sha256": pin, "context_chars": 8}),
                         lambda b: (b["run_id"], b["candidate_sha256"], b["document_id"], b["markdown_sha256"],
                                    b["quote"], b["locator"], b["start"], b["end"], b["window_start"], b["window_end"], b["excerpt"])
                         == (report["run_id"], pin, DOCUMENT_ID, initial["sha256"], initial["quote"], initial["locator"],
                             start, end, left, right, markdown[left:right]), "the exact original quote and its eight-character context"))
    wrong = client.get(evidence, params={"candidate_sha256": "0" * 64})
    results.append(EvaluationResult("policy-wrong-candidate", "source-verification", wrong.status_code == 409,
                                    f"HTTP {wrong.status_code}. Expected rejection of a mismatched candidate digest."))

    selection = {"subject": subject, "predicate": PREDICATE}
    timeline = client.get(BASE + "/entities/timeline", params={**selection, "valid_at": AUGUST, "known_at": BEFORE})
    results.append(_case("policy-timeline-cutoff", "entity-history", timeline,
                         lambda b: b["state"] == "present" and b["subject"] == subject and bool(b["versions"])
                         and all(v["value"]["value"] == field["value"] and initial in v["evidence"]
                                 and v["recorded_from"] <= iso(BEFORE) for v in b["versions"])
                         and b["versions"][-1]["recorded_to"] is None, "only the original limit as known before endorsement"))
    comparison = client.get(BASE + "/entities/changes", params={**selection, "before_valid_at": AUGUST,
                            "after_valid_at": AUGUST, "before_known_at": BEFORE, "after_known_at": AFTER})

    def changed(b):
        if b["state"] != "present" or len(b["changes"]) != 1:
            return False
        item = b["changes"][0]
        old, new = item["before"], item["after"]
        return (item["kind"] == "value_changed" and item["slot"]["subject"] == subject
                and old["value"]["value"] == field["value"] and new["value"]["value"] == "3000000"
                and old["version_id"] != new["version_id"] and initial in old["evidence"] and endorsed in new["evidence"])
    results.append(_case("policy-endorsement-diff", "entity-history", comparison, changed,
                         "one evidenced change from USD 2M to USD 3M at a fixed business date"))
    return results
