"""Authenticated application endpoints used by the chatbot and operational clients."""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from time import monotonic
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.datastructures import MutableHeaders

from pydantic import Field

from .ontology_authoring_api import register_authoring
from .ontology_release_api import register_release
from .operational_api import register_operations
from .guideline_decisions import register_guideline_decisions
from .package_completeness import register_package_completeness
from .workflow_plan import register_workflow_plan
from .submission_workflow import register_submission_workflow
from .guideline_catalog import register_guideline_catalog
from .reasoning_patterns import register_reasoning_patterns
from .retraction_api import register_retractions
from .claim_comparison import register_claim_comparison
from .evidence_search import register_evidence_search
from .entity_history import register_entity_history
from .evidence_api import register_evidence
from .guideline_assessment import register_guideline_assessment
from .conversation_hypotheses import register_conversation_hypotheses
from .policy_scenario import register_policy_scenario
from .policy_questions import register_policy_questions
from .api_responses import CandidateResponse, ContextResponse, FeedbackReceipt, HealthResponse, OntologyDescription, ReviewReceipt
from .archive import read_json
from .auth import demo_principal, restrict_to_release, verifier_from_env
from .contracts import ChatAnswer, ChatRequest, ExtractionProfile, Contract, FeedbackRequest, ReviewRecord
from .pipeline import scoped, scope_prefix, read_optional
from .graph import snapshot_graph
from .ontology import canonical_ttl
from .postgres_graph import ProjectionError, ProjectionLimitExceeded, ProjectionMissing, StaleProjection
from .temporal import TemporalConflict


class ResponseMetadata:
    """Keep authenticated responses private and emit content-free operation telemetry."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        authenticated = bool(dict(scope["headers"]).get(b"authorization"))
        started = monotonic()
        status = 500

        async def response_start(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                if authenticated:
                    MutableHeaders(scope=message)["Cache-Control"] = "private, no-store"
            await send(message)

        try:
            await self.app(scope, receive, response_start)
        finally:
            # A registered operation name is static. URLs and query strings may identify sources.
            route = scope.get("route")
            if route is not None:
                logging.getLogger("ontology_fusion").info("api_request", extra={
                    "operation": route.name, "status_code": status,
                    "duration_ms": round((monotonic() - started) * 1000, 2),
                })


class RequestSizeLimit:
    """Limit incoming bytes before JSON decoding, including chunked gateway requests."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            return await self.app(scope, receive, send)
        limit = (25 if scope["method"] == "PUT" else 16) * 1024 * 1024
        length = dict(scope["headers"]).get(b"content-length", b"")
        if length.isdigit() and (len(length) > 10 or int(length) > limit):
            return await JSONResponse({"detail": "Request body exceeds the size limit"}, status_code=413)(scope, receive, send)
        consumed = 0

        async def bounded_receive():
            nonlocal consumed
            message = await receive()
            consumed += len(message.get("body", b""))
            if consumed > limit:
                raise HTTPException(413, "Request body exceeds the size limit")
            return message

        await self.app(scope, bounded_receive, send)


class ActiveBundle(Contract):
    sha256: str
    ontology_ttl: str
    profile: ExtractionProfile


class CorrectionRequest(Contract):
    original_run: str
    field_name: str
    value: str
    quote: str
    valid_from: str
    feedback_id: str | None = None


class FabricAttachRequest(Contract):
    snapshot: dict
    bindings: dict


class GraphSnapshotQuery(Contract):
    valid_at: str
    known_at: str
    subject: str | None = None
    limit: int = Field(default=500, ge=1, le=5000)


class GraphNeighborsQuery(Contract):
    valid_at: str
    known_at: str
    start_iri: str
    predicate: list[str] = Field(min_length=1, max_length=32)
    max_depth: int = Field(default=2, ge=1, le=3)
    max_nodes: int = Field(default=200, ge=1, le=1000)
    max_edges: int = Field(default=500, ge=1, le=5000)


def create_app(runtime, verifier=None) -> FastAPI:
    app = FastAPI(title="Azure Ontology Fusion", version="1.0.0", docs_url="/docs",
                  description="Governed ontology authoring, extraction and evidence-backed retrieval.",
                  generate_unique_id_function=lambda route: route.name)
    app.add_middleware(RequestSizeLimit)
    app.add_middleware(ResponseMetadata)
    bearer = HTTPBearer(scheme_name="EntraBearer", bearerFormat="JWT", auto_error=False)
    verifier = verifier or (None if runtime.local else verifier_from_env())

    def principal(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if runtime.local:
            return demo_principal()
        if credentials is None:
            raise HTTPException(401, "Bearer API token required", headers={"WWW-Authenticate": "Bearer"})
        return restrict_to_release(verifier.verify(credentials.credentials), runtime.release_knowledge_base)

    @app.exception_handler(PermissionError)
    async def forbidden(request, exc):
        return JSONResponse(status_code=403, content={"error": "Access denied"})

    @app.exception_handler(FileNotFoundError)
    async def missing(request, exc):
        return JSONResponse(status_code=404, content={"error": "Requested artifact was not found"})

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse(status_code=409 if isinstance(exc, TemporalConflict) else 422,
                            content={"error": "Request validation or review precondition failed", "type": type(exc).__name__})

    @app.exception_handler(ProjectionError)
    async def graph_error(request, exc):
        if isinstance(exc, ProjectionMissing):
            return JSONResponse(status_code=404, content={"error": "No active graph generation for this submission"})
        if isinstance(exc, StaleProjection):
            return JSONResponse(status_code=409, content={"error": "Graph is stale and requires a rebuild"})
        if isinstance(exc, ProjectionLimitExceeded):
            return JSONResponse(status_code=422, content={"error": str(exc)})
        return JSONResponse(status_code=503, content={"error": "Graph generation requires operator review"})

    @app.get("/healthz", response_model=HealthResponse)
    def health():
        return {"status": "ok", "mode": "local_replay" if runtime.local else "azure", "version": "0.2.0"}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (Path(__file__).parent / "web/index.html").read_text()

    @app.get("/context", response_model=ContextResponse)
    def context(p=Depends(principal)):
        if runtime.release_knowledge_base is not None:
            p.require("Knowledge.Read", runtime.release_knowledge_base)
        result = {"mode": "local_replay" if runtime.local else "azure", "knowledge_bases": sorted(p.knowledge_bases),
                  "postgres_graph": runtime.postgres_connection_factory is not None, "ontology": runtime.pipeline.bundle.describe()}
        if runtime.local and (runtime.data / "demo-report.json").exists():
            report = json.loads((runtime.data / "demo-report.json").read_text())
            try:
                scoped(p, "insurance", report["submission_id"], "Knowledge.Read")
            except PermissionError:
                return result
            result["demo"] = {k: report[k] for k in ("submission_id", "run_id", "fabric_snapshot_key")}
        return result

    @app.get("/ontology/{knowledge_base}", response_model=OntologyDescription)
    def ontology(knowledge_base: str, p=Depends(principal)):
        p.require("Knowledge.Read", knowledge_base)
        return runtime.pipeline.bundle.describe()

    @app.get("/ontology/{knowledge_base}/bundle", response_model=ActiveBundle)
    def active_bundle(knowledge_base: str, p=Depends(principal)):
        """Download the full vocabulary and extraction profile loaded by this revision."""
        p.require("Knowledge.Read", knowledge_base)
        bundle = runtime.pipeline.bundle
        return ActiveBundle(sha256=bundle.sha256, ontology_ttl=bundle.ttl, profile=bundle.profile)

    @app.post("/chat", response_model=ChatAnswer)
    async def chat(body: ChatRequest, request: Request, p=Depends(principal)):
        scoped(p, body.knowledge_base, body.submission_id, "Knowledge.Read")
        clients = runtime.iq_clients(request.headers.get("authorization", "")[7:], body)
        try:
            return await runtime.chat.answer(p, body, **clients)
        finally:
            for source in ("foundry_iq", "web_iq"):
                if clients.get(source):
                    clients[source].close()

    @app.post("/feedback", status_code=201, response_model=FeedbackReceipt)
    def feedback(body: FeedbackRequest, p=Depends(principal)):
        return runtime.chat.feedback(p, body)

    @app.put("/knowledge/{knowledge_base}/submissions/{submission_id}/documents/{document_id}", status_code=202, response_model=CandidateResponse,
             openapi_extra={"requestBody": {"required": True, "content": {
                 media: {"schema": {"type": "string", "format": "binary"}}
                 for media in ("application/pdf", "text/markdown", "application/octet-stream")}}})
    async def ingest(knowledge_base: str, submission_id: str, document_id: str, request: Request, p=Depends(principal)):
        scoped(p, knowledge_base, submission_id, "Knowledge.Ingest", document_id=document_id)
        data = await request.body()
        return await asyncio.to_thread(runtime.pipeline.stage, p, knowledge_base, submission_id, document_id,
            data, request.headers.get("content-type", "application/octet-stream").split(";", 1)[0])

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/reviews/{run_id}", response_model=CandidateResponse)
    def candidate(knowledge_base: str, submission_id: str, run_id: str, p=Depends(principal)):
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        return runtime.pipeline.candidate(scope, run_id)

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/reviews/{run_id}", response_model=ReviewReceipt)
    def review(knowledge_base: str, submission_id: str, run_id: str, body: ReviewRecord, p=Depends(principal)):
        return runtime.pipeline.approve(p, knowledge_base, submission_id, run_id, body)

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/corrections", status_code=202, response_model=CandidateResponse)
    def correction(knowledge_base: str, submission_id: str, body: CorrectionRequest, p=Depends(principal)):
        return runtime.pipeline.stage_correction(p, knowledge_base, submission_id, **body.model_dump())

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/fabric", status_code=202, response_model=CandidateResponse)
    def fabric(knowledge_base: str, submission_id: str, body: FabricAttachRequest, p=Depends(principal)):
        return runtime.pipeline.stage_fabric(p, knowledge_base, submission_id, body.snapshot, body.bindings)

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/feedback/{feedback_id}")
    def feedback_item(knowledge_base: str, submission_id: str, feedback_id: str, p=Depends(principal)):
        from .contracts import identifier
        scope = scoped(p, knowledge_base, submission_id, "Fact.Approver")
        result = read_json(runtime.pipeline.archive, f"{scope_prefix(scope)}/feedback/{identifier(feedback_id)}.json")
        resolution = read_optional(runtime.pipeline.archive, f"{scope_prefix(scope)}/feedback/{feedback_id}/resolution.json")
        return {**result, "resolution": resolution}

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/graph", response_class=Response,
             responses={200: {"content": {"text/turtle": {"schema": {"type": "string"}}}}})
    def graph(knowledge_base: str, submission_id: str, valid_at: str, known_at: str, p=Depends(principal)):
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        graph = snapshot_graph(scope, runtime.pipeline.store.as_of(scope, valid_at=valid_at, known_at=known_at),
                               valid_at=valid_at, known_at=known_at,
                               ontology=runtime.pipeline.bundle.graph)
        return Response(canonical_ttl(graph), media_type="text/turtle")

    def graph_reader(knowledge_base: str, submission_id: str, p=Depends(principal)):
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        if runtime.postgres_connection_factory is None:
            raise HTTPException(503, "Persistent graph queries require a configured PostgreSQL runtime")
        return scope, runtime.graph_projector(scope)

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/graph/snapshot")
    def graph_snapshot(query: Annotated[GraphSnapshotQuery, Query()], reader=Depends(graph_reader)):
        """Read approved assertions and provenance at both requested times."""
        scope, projector = reader
        return projector.snapshot(scope, valid_at=query.valid_at, known_at=query.known_at,
                                  subject=query.subject, limit=query.limit)

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/graph/neighbors")
    def graph_neighbors(query: Annotated[GraphNeighborsQuery, Query()], reader=Depends(graph_reader)):
        """Traverse approved outgoing relationships at both requested times."""
        scope, projector = reader
        return projector.neighbors(scope, valid_at=query.valid_at, known_at=query.known_at,
                                   start_iri=query.start_iri, predicates=query.predicate,
                                   max_depth=query.max_depth, max_nodes=query.max_nodes, max_edges=query.max_edges)

    register_authoring(app, runtime, principal)
    register_release(app, runtime, principal)
    register_operations(app, runtime, principal)
    register_guideline_decisions(app, runtime, principal)
    register_package_completeness(app, runtime, principal)
    register_workflow_plan(app, runtime, principal)
    register_submission_workflow(app, runtime, principal)
    register_guideline_catalog(app, runtime, principal)
    register_reasoning_patterns(app, runtime, principal)
    register_retractions(app, runtime, principal)
    register_claim_comparison(app, runtime, principal)
    register_evidence_search(app, runtime, principal)
    register_entity_history(app, runtime, principal)
    register_evidence(app, runtime, principal)
    register_guideline_assessment(app, runtime, principal)
    register_conversation_hypotheses(app, runtime, principal)
    register_policy_scenario(app, runtime, principal)
    register_policy_questions(app, runtime, principal)
    return app
