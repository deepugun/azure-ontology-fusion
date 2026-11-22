"""Authenticated application endpoints used by the chatbot and operational clients."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from pydantic import Field

from .archive import read_json
from .auth import demo_principal, restrict_to_release, verifier_from_env
from .contracts import ChatRequest, Contract, FeedbackRequest, ReviewRecord
from .pipeline import scoped, scope_prefix, read_optional
from .graph import snapshot_graph
from .ontology import canonical_ttl
from .postgres_graph import ProjectionError, ProjectionLimitExceeded, ProjectionMissing, StaleProjection
from .temporal import TemporalConflict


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
    app = FastAPI(title="Azure Ontology Fusion", version="0.2.0", docs_url="/docs")
    verifier = verifier or (None if runtime.local else verifier_from_env())

    def principal(request: Request):
        if runtime.local:
            return demo_principal()
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "Bearer API token required")
        return restrict_to_release(verifier.verify(auth[7:]), runtime.release_knowledge_base)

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

    @app.get("/healthz")
    def health():
        return {"status": "ok", "mode": "local_replay" if runtime.local else "azure", "version": "0.2.0"}

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (Path(__file__).parent / "web/index.html").read_text()

    @app.get("/context")
    def context(p=Depends(principal)):
        if runtime.release_knowledge_base is not None:
            p.require("Knowledge.Read", runtime.release_knowledge_base)
        result = {"mode": "local_replay" if runtime.local else "azure", "knowledge_bases": sorted(p.knowledge_bases),
                  "postgres_graph": runtime.postgres_connection_factory is not None, "ontology": runtime.pipeline.bundle.describe()}
        if runtime.local and (runtime.data / "demo-report.json").exists():
            report = json.loads((runtime.data / "demo-report.json").read_text())
            result["demo"] = {k: report[k] for k in ("submission_id", "run_id", "fabric_snapshot_key")}
        return result

    @app.get("/ontology/{knowledge_base}")
    def ontology(knowledge_base: str, p=Depends(principal)):
        p.require("Knowledge.Read", knowledge_base)
        return runtime.pipeline.bundle.describe()

    @app.post("/chat")
    async def chat(body: ChatRequest, request: Request, p=Depends(principal)):
        p.require("Knowledge.Read", body.knowledge_base)
        clients = runtime.iq_clients(request.headers.get("authorization", "")[7:], body)
        try:
            return await runtime.chat.answer(p, body, **clients)
        finally:
            for source in ("foundry_iq", "web_iq"):
                if clients.get(source):
                    clients[source].close()

    @app.post("/feedback", status_code=201)
    def feedback(body: FeedbackRequest, p=Depends(principal)):
        return runtime.chat.feedback(p, body)

    @app.put("/knowledge/{knowledge_base}/submissions/{submission_id}/documents/{document_id}", status_code=202)
    async def ingest(knowledge_base: str, submission_id: str, document_id: str, request: Request, p=Depends(principal)):
        scoped(p, knowledge_base, submission_id, "Knowledge.Ingest")
        # Stream-bounded read; do not trust client Content-Length alone.
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > 25 * 1024 * 1024:
                raise HTTPException(413, "Document exceeds 25 MiB")
            chunks.append(chunk)
        return await asyncio.to_thread(runtime.pipeline.stage, p, knowledge_base, submission_id, document_id,
            b"".join(chunks), request.headers.get("content-type", "application/octet-stream").split(";", 1)[0])

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/reviews/{run_id}")
    def candidate(knowledge_base: str, submission_id: str, run_id: str, p=Depends(principal)):
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        return runtime.pipeline.candidate(scope, run_id)

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/reviews/{run_id}")
    def review(knowledge_base: str, submission_id: str, run_id: str, body: ReviewRecord, p=Depends(principal)):
        return runtime.pipeline.approve(p, knowledge_base, submission_id, run_id, body)

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/corrections", status_code=202)
    def correction(knowledge_base: str, submission_id: str, body: CorrectionRequest, p=Depends(principal)):
        return runtime.pipeline.stage_correction(p, knowledge_base, submission_id, **body.model_dump())

    @app.post("/knowledge/{knowledge_base}/submissions/{submission_id}/fabric", status_code=202)
    def fabric(knowledge_base: str, submission_id: str, body: FabricAttachRequest, p=Depends(principal)):
        return runtime.pipeline.stage_fabric(p, knowledge_base, submission_id, body.snapshot, body.bindings)

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/feedback/{feedback_id}")
    def feedback_item(knowledge_base: str, submission_id: str, feedback_id: str, p=Depends(principal)):
        from .contracts import identifier
        scope = scoped(p, knowledge_base, submission_id, "Fact.Approver")
        result = read_json(runtime.pipeline.archive, f"{scope_prefix(scope)}/feedback/{identifier(feedback_id)}.json")
        resolution = read_optional(runtime.pipeline.archive, f"{scope_prefix(scope)}/feedback/{feedback_id}/resolution.json")
        return {**result, "resolution": resolution}

    @app.get("/knowledge/{knowledge_base}/submissions/{submission_id}/graph")
    def graph(knowledge_base: str, submission_id: str, valid_at: str, known_at: str, p=Depends(principal)):
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        graph = snapshot_graph(scope, runtime.pipeline.store.history(scope), valid_at=valid_at, known_at=known_at,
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

    return app
