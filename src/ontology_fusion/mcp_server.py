"""MCP tools over the SAME ontology, authorization, temporal retrieval and feedback services."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import os
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import HTTPException
from mcp.types import ToolAnnotations
from pydantic import Field

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.middleware.auth_context import get_access_token

from .auth import demo_principal, restrict_to_release, verifier_from_env
from .contracts import ChatRequest, FeedbackRequest, Principal
from .evidence_api import Sha256
from .evidence_search import EvidenceSearch, EvidenceSearchRequest, approved_evidence_search
from .guideline_assessment import CatalogMinimumLimitAssessment
from .guideline_catalog import GuidelineTimes, assess_catalog_guideline
from .pipeline import scoped
from .postgres_graph import ProjectionError, ProjectionLimitExceeded, ProjectionMissing, StaleProjection
from .runtime import create_runtime
from .telemetry import configure_telemetry, traced


class EntraMCPVerifier(TokenVerifier):
    def __init__(self, verifier):
        self.verifier = verifier

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            principal = self.verifier.verify(token)
            import jwt
            # Signature/audience/issuer were verified above. These two fields only govern expiry/client metadata.
            claims = jwt.decode(token, options={"verify_signature": False})
            if not isinstance(claims.get("scp", ""), str) or not isinstance(claims.get("azp", ""), str):
                return None
            return AccessToken(token=token, client_id=claims.get("azp", ""), scopes=claims.get("scp", "").split(),
                               expires_at=claims["exp"], subject=principal.subject_id,
                               claims={"principal": principal.model_dump(mode="json")})
        except (PermissionError, KeyError, ValueError, TypeError):
            return None


def build_server(runtime, *, host="127.0.0.1", port=8001, verifier=None):
    access = os.getenv("FUSION_MCP_ACCESS", "read-write")
    if access not in {"read-only", "read-write"}:
        raise ValueError("FUSION_MCP_ACCESS must be read-only or read-write")
    kwargs = {}
    if not runtime.local:
        verifier = verifier or verifier_from_env()
        resource = os.environ["FUSION_MCP_RESOURCE_URL"]
        url = urlsplit(resource)
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or url.password is not None or "?" in resource or "#" in resource
                or "\\" in resource or any(char.isspace() for char in resource)):
            raise ValueError("FUSION_MCP_RESOURCE_URL must be an absolute HTTPS endpoint without credentials, query or fragment")
        kwargs = {"token_verifier": EntraMCPVerifier(verifier), "auth": AuthSettings(
            issuer_url=verifier.issuer, resource_server_url=resource, required_scopes=[])}
    elif host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("unauthenticated local replay must bind to loopback")
    instructions = ("Read approved ontology and evidence within your granted knowledge base."
                    if access == "read-only" else
                    "Evidence retrieval and review feedback. Feedback never directly changes ontology or canonical facts.")
    mcp = FastMCP("Azure Ontology Fusion", host=host, port=port, json_response=True, stateless_http=True,
                  instructions=instructions, **kwargs)
    read_only = ToolAnnotations(readOnlyHint=True)

    def caller():
        if runtime.local:
            return demo_principal(), ""
        token = get_access_token()
        if not token or not token.claims:
            raise PermissionError("validated MCP access token required")
        principal = Principal.model_validate(token.claims["principal"])
        return restrict_to_release(principal, runtime.release_knowledge_base), token.token

    @mcp.tool(annotations=read_only)
    @traced("mcp.get_ontology")
    def get_ontology(knowledge_base: str) -> dict:
        """Return the active release version, SHA-256 digest, extraction fields and relationship mappings."""
        principal, _ = caller()
        principal.require("Knowledge.Read", knowledge_base)
        return runtime.pipeline.bundle.describe()

    @mcp.tool(annotations=read_only)
    @traced("mcp.query_facts")
    def query_facts(knowledge_base: str, submission_id: str, valid_at: str, known_at: str) -> dict:
        """Retrieve approved facts as of BOTH business time and system knowledge time."""
        principal, _ = caller()
        scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Read")
        return {"ontology": runtime.pipeline.bundle.describe(), "facts": [f.to_dict() for f in
            runtime.pipeline.store.as_of(scope, valid_at=valid_at, known_at=known_at)]}

    @contextmanager
    def authorized_evidence_reader():
        # Application HTTP errors contain the public validation or release message.
        # Storage/driver exceptions may carry private endpoint or row information.
        try:
            principal, _ = caller()
            yield principal
        except PermissionError:
            raise ToolError("Access denied") from None
        except HTTPException as exc:
            raise ToolError(str(exc.detail)) from None
        except ValueError:
            raise ToolError("Invalid evidence query or result exceeds application limits") from None
        except Exception:
            raise ToolError("Evidence service is unavailable") from None

    @mcp.tool(annotations=read_only)
    @traced("mcp.search_approved_evidence")
    def search_approved_evidence(knowledge_base: str, submission_id: str,
                                 request: EvidenceSearchRequest) -> EvidenceSearch:
        """Search approved fields at both times, optionally within one relationship hop of a root subject IRI."""
        with authorized_evidence_reader() as principal:
            return approved_evidence_search(runtime, principal, knowledge_base, submission_id, request)

    @mcp.tool(annotations=read_only)
    @traced("mcp.assess_published_gl_guideline")
    def assess_published_gl_guideline(knowledge_base: str, submission_id: str,
                                     guideline_sha256: Sha256, times: GuidelineTimes) -> CatalogMinimumLimitAssessment:
        """Compare approved GL evidence with a pinned published USD guideline at its valid and known times."""
        with authorized_evidence_reader() as principal:
            return assess_catalog_guideline(runtime, principal, knowledge_base, submission_id, guideline_sha256, times)

    if not runtime.local and runtime.postgres_connection_factory is not None:
        @contextmanager
        def graph_read(knowledge_base: str, submission_id: str):
            # MCP serializes tool exceptions into client-visible text.
            try:
                principal, _ = caller()
                scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Read")
                yield scope, runtime.graph_projector(scope)
            except PermissionError:
                raise ToolError("Access denied") from None
            except ProjectionMissing:
                raise ToolError("No active graph generation for this submission") from None
            except StaleProjection:
                raise ToolError("Graph is stale and requires a rebuild") from None
            except ProjectionLimitExceeded as exc:
                raise ToolError(str(exc)) from None
            except ProjectionError:
                raise ToolError("Graph generation requires operator review") from None
            except ValueError:
                raise ToolError("Invalid graph query parameters") from None
            except Exception:
                raise ToolError("PostgreSQL graph is unavailable") from None

        @mcp.tool(annotations=read_only)
        @traced("mcp.graph_snapshot")
        def graph_snapshot(
            knowledge_base: str, submission_id: str, valid_at: str, known_at: str,
            subject: str | None = None, limit: Annotated[int, Field(ge=1, le=5000)] = 500,
        ) -> dict:
            """Read approved assertions and their evidence from the fresh graph at both times.

            Supply an optional subject IRI to narrow the snapshot to one entity.
            """
            with graph_read(knowledge_base, submission_id) as (scope, projector):
                return projector.snapshot(scope, valid_at=valid_at, known_at=known_at, subject=subject, limit=limit)

        @mcp.tool(annotations=read_only)
        @traced("mcp.graph_neighbors")
        def graph_neighbors(
            knowledge_base: str, submission_id: str, valid_at: str, known_at: str,
            start_iri: str, predicates: Annotated[list[str], Field(min_length=1, max_length=32)],
            max_depth: Annotated[int, Field(ge=1, le=3)] = 2,
            max_nodes: Annotated[int, Field(ge=1, le=1000)] = 200,
            max_edges: Annotated[int, Field(ge=1, le=5000)] = 500,
        ) -> dict:
            """Follow approved outgoing relationships in the fresh graph at both times.

            Select relationship IRIs from the ontology. Edges include supporting fact evidence.
            """
            with graph_read(knowledge_base, submission_id) as (scope, projector):
                return projector.neighbors(
                    scope, start_iri=start_iri, predicates=predicates, valid_at=valid_at, known_at=known_at,
                    max_depth=max_depth, max_nodes=max_nodes, max_edges=max_edges,
                )

    if access == "read-only":
        # Chat can query external sources and always archives an answer for feedback.
        return mcp

    @mcp.tool()
    @traced("mcp.ask_knowledge")
    async def ask_knowledge(request: ChatRequest) -> dict:
        """Answer from scoped facts and explicitly selected IQ sources, with citations and availability."""
        principal, token = caller()
        scoped(principal, request.knowledge_base, request.submission_id, "Knowledge.Read")
        clients = runtime.iq_clients(token, request)
        try:
            answer = await runtime.chat.answer(principal, request, **clients)
            return answer.model_dump()
        finally:
            for source in ("foundry_iq", "web_iq"):
                if clients.get(source):
                    clients[source].close()

    @mcp.tool()
    @traced("mcp.submit_feedback")
    def submit_feedback(request: FeedbackRequest) -> dict:
        """Create an idempotent review item for your answer. Does not approve a fact or change ontology."""
        principal, _ = caller()
        return runtime.chat.feedback(principal, request)

    return mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--data", type=Path, default=Path(".local/demo"))
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    if args.live and args.transport == "stdio":
        parser.error("Azure mode requires authenticated streamable-http transport")
    if args.live:
        configure_telemetry()
    server = build_server(create_runtime(args.project, args.data, live=args.live), host=args.host, port=args.port)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
