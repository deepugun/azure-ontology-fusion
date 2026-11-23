"""One approved document can be reinterpreted without buying a second conversion."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Barrier, Event, local
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import ReviewRecord
from ontology_fusion.integrations.http import IntegrationError
from ontology_fusion.ontology import OntologyBundle
from ontology_fusion.runtime import create_runtime

ROOT = Path(__file__).resolve().parents[1]
RAW = (ROOT / "examples/submission/submission.md").read_bytes()


@pytest.fixture
def pipe(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.pipeline.parser_revision = "fixture-analyzer-1"
    parser = runtime.pipeline.parser
    runtime.pipeline.parser = Mock(wraps=parser)
    yield runtime.pipeline
    runtime.pipeline.store.close()


def stage(pipe, submission="submission-001", raw=RAW, media="text/markdown"):
    return pipe.stage(demo_principal(), "insurance", submission, "submission-001", raw, media)


def test_reinterpretation_reuses_only_conversion_for_new_release(pipe):
    first = stage(pipe)
    pipe.bundle = OntologyBundle(pipe.bundle.ttl, pipe.bundle.profile.model_copy(update={"version": "2.0"}))
    second = stage(pipe)
    assert first["status"] == second["status"] == "review_required"
    assert first["ontology_sha256"] != second["ontology_sha256"]
    assert first["candidate_sha256"] != second["candidate_sha256"]
    assert first["run_id"] != second["run_id"] and first["markdown_sha256"] == second["markdown_sha256"]
    assert all(fact["ontology_version"] == "2.0" for fact in second["facts"])
    pipe.parser.analyze_bytes.assert_called_once()


def test_change_to_source_scope_analyzer_or_media_causes_new_conversion(pipe):
    stage(pipe)
    stage(pipe, submission="submission-002")
    stage(pipe, raw=RAW + b"\n")
    pipe.parser_revision = "fixture-analyzer-2"
    stage(pipe)
    stage(pipe, media="text/plain")
    assert pipe.parser.analyze_bytes.call_count == 5


def test_shared_conversion_checks_integrity_before_reextraction(pipe):
    stage(pipe)
    checkpoint, = pipe.archive.root.glob("**/parses/*.json")
    original = json.loads(checkpoint.read_text())
    original["parsed"]["markdown"] += "untrusted changes"
    checkpoint.write_text(json.dumps(original))
    pipe.recovery_passes = 1
    with pytest.raises(ValueError, match="integrity"):
        stage(pipe)
    pipe.parser.analyze_bytes.assert_called_once()


def test_concurrent_cold_parses_use_one_immutable_published_result(pipe):
    barrier = Barrier(2)
    def parse(_analyzer_id, content, _media):
        invocation = barrier.wait(timeout=5)
        return SimpleNamespace(markdown=content.decode(), raw_response={"execution": invocation})
    pipe.parser.analyze_bytes.side_effect = parse
    key = "immutable/cold-race.json"
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Distinguishable simulated upstream results for the same key exercise a publication race.
        a, b = pool.map(lambda value: pipe._parse_document(key, value, "text/markdown"), (b"one", b"one"))
    assert a == b == pipe._parse_document(key, b"one", "text/markdown")
    assert pipe.parser.analyze_bytes.call_count == 2


def test_identical_http_requests_share_candidate_despite_distinct_grounded_model_results(tmp_path):
    runtime = create_runtime(ROOT, tmp_path)
    runtime.pipeline.parser_revision = "fixture-analyzer-1"
    complete = runtime.pipeline.model.complete_json
    barrier = Barrier(2)

    def model(*args, **kwargs):
        response = complete(*args, **kwargs)
        if barrier.wait(timeout=8) == 0:
            # The complete line and its value are both correct verbatim citations.
            obs = response["policyNumber"]
            offset = obs["quote"].index(obs["value"])
            obs.update(quote=obs["value"], start=obs["start"] + offset, end=obs["start"] + offset + len(obs["value"]))
        return response

    runtime.pipeline.model.complete_json = model
    base = "/knowledge/insurance/submissions/submission-001"
    try:
        with TestClient(create_app(runtime)) as client, ThreadPoolExecutor(max_workers=2) as pool:
            def upload():
                return client.put(base + "/documents/policy", content=RAW, headers={"Content-Type": "text/markdown"})
            a, b = [future.result(timeout=12) for future in [pool.submit(upload), pool.submit(upload)]]
            assert a.status_code == b.status_code == 202
            assert a.json() == b.json()
            candidate = a.json()
            assert candidate["status"] == "review_required"
            assert client.get(f"{base}/reviews/{candidate['run_id']}").json() == candidate
            fields = json.loads(runtime.pipeline.archive.read(candidate["fields_key"]))["fields"]
            identity = next(f for f in candidate["facts"] if f["slot"]["predicate"].endswith("/PolicyNumber"))
            assert fields["policyNumber"]["quote"] == identity["evidence"][0]["quote"]
    finally:
        runtime.pipeline.store.close()


def test_slow_candidate_writer_observes_original_when_approval_races_publication(pipe, monkeypatch):
    slow, resume = Event(), Event()
    caller = local()
    revision = pipe.store.revision

    def wait_for_approval(scope, slot):
        if getattr(caller, "is_slow", False):
            slow.set()
            assert resume.wait(timeout=8)
        return revision(scope, slot)

    monkeypatch.setattr(pipe.store, "revision", wait_for_approval)
    def slow_stage():
        caller.is_slow = True
        return stage(pipe)

    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(slow_stage)
        try:
            assert slow.wait(timeout=8)
            original = stage(pipe)
            receipt = pipe.approve(demo_principal(), "insurance", "submission-001", original["run_id"],
                                   ReviewRecord(candidate_sha256=original["candidate_sha256"], decision="approve",
                                                rationale="Reviewed the original policy evidence."))
            assert receipt["status"] == "committed"
        finally:
            resume.set()
        assert waiting.result(timeout=8) == original


@pytest.mark.parametrize("error", [ValueError, IntegrationError])
def test_publication_error_without_an_existing_checkpoint_is_propagated(pipe, monkeypatch, error):
    def unavailable(*args):
        raise error("Fixture archive could not publish")
    monkeypatch.setattr(pipe.archive, "put_immutable", unavailable)
    with pytest.raises(error, match="Fixture archive could not publish"):
        pipe._parse_document("immutable/unavailable.json", RAW, "text/markdown")
