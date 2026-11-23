"""Drive the packaged HTML through a gateway prefix and the real application HTTP routes."""
from contextlib import closing
import json
import os
from pathlib import Path
from queue import Empty, Queue
import shutil
import socket
import subprocess
from threading import Thread
from unittest.mock import Mock

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
import pytest
import uvicorn

from ontology_fusion.api import create_app
from ontology_fusion.auth import demo_principal
from ontology_fusion.demo import run_demo
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import Scope


ROOT = Path(__file__).resolve().parents[1]
BROWSER = shutil.which("chromium") or shutil.which("google-chrome") or shutil.which("chromium-browser")


@pytest.fixture
def workbench_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("FUSION_ONTOLOGY_DIR", str(ROOT / "ontology/baseline"))
    monkeypatch.setenv("FUSION_RECOVERY_PASSES", "0")
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
    if dsn:
        from scripts.demo_postgres_graph import apply_endorsement, isolated_schema, seed_sample

        with isolated_schema(dsn) as schema:
            sample = seed_sample(schema.connect, tmp_path / "artifacts")
            runtime = create_runtime(ROOT, tmp_path / "runtime")
            with closing(runtime.pipeline.store):
                runtime.pipeline = sample.pipeline
                runtime.chat.store = sample.pipeline.store
                runtime.postgres_connection_factory = schema.connect
                # This projection precedes the approved endorsement and will initially return 409.
                runtime.graph_projector(sample.scope).rebuild(sample.scope)
                apply_endorsement(sample)
                yield runtime, sample.original_run_id
    else:
        report = run_demo(ROOT, tmp_path / "fixture")
        runtime = create_runtime(ROOT, tmp_path / "fixture")
        with closing(runtime.pipeline.store):
            yield runtime, report["run_id"]


@pytest.mark.skipif(BROWSER is None, reason="Headless Chromium is required for the browser interaction test")
def test_workbench_uses_authenticated_prefixed_api_and_clears_old_scope(tmp_path, workbench_runtime):
    runtime, run_id = workbench_runtime
    runtime.local = False
    runtime.release_knowledge_base = "insurance"
    identity = Mock()
    reader = demo_principal().model_copy(update={"roles": frozenset({"Knowledge.Read"})})
    identity.verify.side_effect = lambda token: reader if token == "reader-token" else demo_principal()
    gateway = FastAPI()
    gateway.mount("/ontology-fusion/v1", create_app(runtime, identity))
    observed = Queue()
    scope = Scope("demo-tenant", "insurance", "submission-001")
    starting_facts = [fact.to_dict() for fact in runtime.pipeline.store.history(scope)]

    @gateway.post("/test-result")
    def finish(result: dict):
        observed.put(result)

    @gateway.get("/exercise", response_class=HTMLResponse)
    def exercise():
        return """<!doctype html><iframe title="Application" style="width:320px;height:700px;border:0" src="/ontology-fusion/v1/#policy-workbench"></iframe>
<script>
document.querySelector('iframe').onload = async function () {
  const doc = this.contentDocument;
  const field = id => doc.getElementById(id);
  function check(ok, reason) { if (!ok) throw Error(reason); }
  function set(id, value) {
    field(id).value = value;
    field(id).dispatchEvent(new Event('input', {bubbles:true}));
  }
  async function text(id, expected) {
    for (let n=0; n<250; n++) {
      if (field(id).textContent.includes(expected)) return;
      await new Promise(r => setTimeout(r,20));
    }
    throw Error(id + ' did not show ' + expected);
  }
  try {
    check(!field('policy-workbench').hidden && field('assistant').hidden, 'workbench navigation');
    field('policy-form').requestSubmit();
    await text('policy-output','Bearer API token required');
    set('token','test-token');
    field('token').dispatchEvent(new Event('change'));
    await text('mode','authenticated retrieval');
    const ids = Array.from(doc.querySelectorAll('[id]'), n => n.id);
    check(ids.length === new Set(ids).size, 'duplicate ID');
    for (const control of doc.querySelectorAll('#policy-workbench input')) check(control.labels.length, 'missing label');
    field('policy-form').requestSubmit();
    await text('policy-output','USD 3000000');
    const answer = Array.from(field('policy-output').querySelectorAll('details')).find(
      d => d.querySelector('summary')?.textContent.includes('answer · EachOccurrenceLimit'));
    answer.open = true;
    answer.querySelector('button').click();
    check(doc.activeElement === field('history-subject'), 'entity selection focus');
    field('history-form').requestSubmit(field('history-form').querySelector('[value=timeline]'));
    await text('history-output','Recorded versions');
    check(field('history-output').textContent.includes('3000000'), 'history limit');
    set('prior-valid','2026-08-01T00:00:00');
    set('prior-known','2026-11-10T00:00:00');
    field('history-form').requestSubmit(field('history-form').querySelector('[value=changes]'));
    await text('history-output','Changed facts (1)');
    check(['2000000','3000000'].every(v=>field('history-output').textContent.includes(v)), 'comparison values');
    set('minimum','2500000');
    field('minimum-form').requestSubmit();
    await text('minimum-output','meets minimum');
    check(field('minimum-output').textContent.includes('version 2'), 'rule version');
    set('review-run', RUN_ID);
    field('verify-form').requestSubmit();
    await text('review-output','Candidate SHA-256');
    const citations = field('document-citation');
    citations.value = Array.from(citations.options).find(o=>o.text.startsWith('EachOccurrenceLimit')).value;
    field('review-output').querySelector('button').click();
    await text('review-output','Verified source quote');
    check(field('review-output').querySelector('mark').textContent === 'Each Occurrence Limit: $2,000,000 USD', 'source text');
    if (HAS_POSTGRES) {
      const identity = Array.from(field('policy-output').querySelectorAll('details')).find(
        d => d.querySelector('summary')?.textContent.includes('identity · PolicyNumber'));
      identity.open = true;
      identity.querySelector('button').click();
      const root = field('history-subject').value;
      const relationship = field('neighbor-predicate');
      check(Array.from(relationship.options).every(o=>o.value.startsWith('https://example.org/insurance/')), 'ontology predicate options');
      relationship.value = 'https://example.org/insurance/HasCoverage';
      const neighbors = field('history-form').querySelector('[value=neighbors]');
      field('history-form').requestSubmit(neighbors);
      await text('history-output','projection is stale');
      const path = '/ontology-fusion/v1/knowledge/insurance/submissions/submission-001';
      const auth = {Authorization:'Bearer test-token'};
      check((await fetch(path+'/graph/rebuild',{method:'POST',headers:auth})).ok, 'graph setup failed');
      const query = new URLSearchParams({start_iri:root,predicate:relationship.value,max_depth:1,
        valid_at:'2026-08-01T00:00:00Z',known_at:'2026-11-20T23:59:59Z'});
      const expected = (await (await fetch(path+'/graph/neighbors?'+query,{headers:auth})).json()).edges[0];
      check(expected.predicate_iri === relationship.value && expected.evidence.length, 'real projected edge');
      field('history-form').requestSubmit(neighbors);
      await text('history-output','Outgoing relationships (1)');
      for (const value of [expected.object_iri,expected.version_id,expected.assertion_id,expected.evidence[0].quote])
        check(field('history-output').textContent.includes(value), 'edge provenance');
      for (const detail of field('history-output').querySelectorAll('details')) detail.open=true;
      check(doc.documentElement.scrollWidth === doc.documentElement.clientWidth, 'narrow graph results overflow');
      Array.from(field('history-output').querySelectorAll('button')).find(b=>b.textContent.includes('related entity')).click();
      await text('history-output','No outgoing matches');
      check(field('history-subject').value === expected.object_iri, 'related entity navigation');
      set('submission','unprojected'); set('history-subject',root);
      field('history-form').requestSubmit(neighbors);
      await text('history-output','No active graph projection');
      set('submission','submission-001');
      set('review-run',RUN_ID); field('verify-form').requestSubmit();
      await text('review-output','Candidate SHA-256');
    } else {
      await text('neighbor-capability','requires a configured PostgreSQL projection');
    }
    const pin = field('review-output').querySelector('p').textContent.split(' ').at(-1);
    const run = field('review-run').value;
    Array.from(field('review-output').querySelectorAll('button')).find(b=>b.textContent.includes('submission review')).click();
    await text('workflow-output','not started · version 0');
    check(field('workflow-run').value === run && field('workflow-digest').value === pin, 'citation candidate handoff');
    set('workflow-rationale','Check extracted limit.');
    let confirmed = false, confirmation;
    doc.defaultView.confirm = message => { confirmation = message; return confirmed; };
    field('workflow-stage').form.requestSubmit();
    await text('workflow-output','canceled');
    check(confirmation.includes(run) && confirmation.includes(pin) && confirmation.includes('version: 0'),
      'confirmation did not bind run, digest and stage version');
    const workflowPath = '/ontology-fusion/v1/knowledge/insurance/submissions/submission-001/workflow';
    const auth = {'Content-Type':'application/json',Authorization:'Bearer test-token'};
    check((await (await fetch(workflowPath,{headers:auth})).json()).version === 0, 'canceled transition wrote');
    const winner = await fetch(workflowPath + '/transitions',{method:'POST',headers:auth,body:JSON.stringify({
      stage:'in_review',expected_version:0,run_id:run,candidate_sha256:pin,command_id:'other-writer',rationale:'Parallel review.'})});
    check(winner.ok, 'concurrent write setup');
    confirmed = true;
    field('workflow-stage').form.requestSubmit();
    await text('workflow-output','Refresh the review stage');
    check(field('workflow-stage').closest('fieldset').disabled, 'stale command can still submit');
    field('refresh-workflow').click();
    await text('workflow-output','in review · version 1');
    check(field('workflow-run').readOnly && field('workflow-run').value === run && field('workflow-digest').value === pin,
      'reviewer binding not fixed');
    set('workflow-stage','changes_requested'); set('workflow-rationale','Clarify the effective date.');
    field('workflow-stage').form.requestSubmit();
    await text('workflow-output','changes requested · version 2');
    check(confirmation.includes('changes_requested') && confirmation.includes('version: 1'), 'per-transition confirmation');
    Array.from(field('workflow-output').querySelectorAll('button')).find(b=>b.textContent.includes('integrity')).click();
    await text('workflow-output','2 events checked at version 2');
    await text('workflow-output','expected revision and hash');
    set('token','reader-token'); field('token').dispatchEvent(new Event('change'));
    field('refresh-workflow').click();
    await text('workflow-output','changes requested · version 2');
    check(!field('workflow-stage'), 'reader has stage-change controls');
    set('known','2026-10-01T00:00:00');
    check(field('policy-output').childElementCount === 0 && !field('document-citation'), 'cleared old results');
    field('policy-form').requestSubmit();
    await text('policy-output','missing evidence');
    set('kb','unauthorized');
    field('policy-form').requestSubmit();
    await text('policy-output','Access denied');
    check(!field('review-run').value && !field('history-subject').value, 'cleared scoped inputs');
    field('assistant-link').click();
    await new Promise(resolve => setTimeout(resolve,30));
    check(!field('assistant').hidden && field('policy-workbench').hidden, 'return to assistant');
    await fetch('/test-result',{method:'POST',headers:{'Content-Type':'application/json'},body:'{"passed":true}'});
  } catch(e) {
    await fetch('/test-result',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({error:e.message})});
  }
};
</script>""".replace("RUN_ID", json.dumps(run_id)).replace("HAS_POSTGRES", json.dumps(runtime.postgres_connection_factory is not None))

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        host, port = sock.getsockname()
        server = uvicorn.Server(uvicorn.Config(gateway, log_level="error", access_log=False))
        serving = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        serving.start()
        try:
            with subprocess.Popen([BROWSER, "--headless", "--no-sandbox", "--disable-dev-shm-usage",
                                   "--disable-background-networking", "--disable-extensions",
                                   "--no-first-run", f"--user-data-dir={tmp_path / 'browser'}",
                                   f"http://{host}:{port}/exercise"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
                try:
                    assert observed.get(timeout=40) == {"passed": True}
                except Empty:
                    pytest.fail("Headless browser did not finish the workbench interaction")
                finally:
                    browser.terminate()
        finally:
            server.should_exit = True
            serving.join(timeout=10)
        assert [fact.to_dict() for fact in runtime.pipeline.store.history(scope)] == starting_facts
    assert identity.verify.call_count >= 8
    assert {call.args[0] for call in identity.verify.call_args_list} == {"test-token", "reader-token"}
