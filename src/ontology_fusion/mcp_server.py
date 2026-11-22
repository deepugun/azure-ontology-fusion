"""MCP tools over the SAME ontology, authorization, temporal retrieval and feedback services."""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.auth.middleware.auth_context import get_access_token

from .auth import demo_principal, verifier_from_env
from .contracts import ChatRequest, FeedbackRequest, Principal
from .pipeline import scoped
from .runtime import create_runtime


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
    kwargs = {}
    if not runtime.local:
        verifier = verifier or verifier_from_env()
        resource = os.environ["FUSION_MCP_RESOURCE_URL"]
        if not resource.startswith("https://"):
            raise ValueError("deployed MCP resource URL must use HTTPS")
        kwargs = {"token_verifier": EntraMCPVerifier(verifier), "auth": AuthSettings(
            issuer_url=verifier.issuer, resource_server_url=resource, required_scopes=[])}
    elif host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("unauthenticated local replay must bind to loopback")
    mcp = FastMCP("Azure Ontology Fusion", host=host, port=port, json_response=True, stateless_http=True,
        instructions="Evidence retrieval and review feedback. Feedback never directly changes ontology or canonical facts.", **kwargs)

    def caller():
        if runtime.local:
            return demo_principal(), ""
        token = get_access_token()
        if not token or not token.claims:
            raise PermissionError("validated MCP access token required")
        return Principal.model_validate(token.claims["principal"]), token.token

    @mcp.tool()
    def get_ontology(knowledge_base: str) -> dict:
        """Return the approved ontology version, field meanings and relationship mappings."""
        principal, _ = caller()
        principal.require("Knowledge.Read", knowledge_base)
        return runtime.pipeline.bundle.describe()

    @mcp.tool()
    def query_facts(knowledge_base: str, submission_id: str, valid_at: str, known_at: str) -> dict:
        """Retrieve approved facts as of BOTH business time and system knowledge time."""
        principal, _ = caller()
        scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Read")
        return {"ontology": runtime.pipeline.bundle.describe(), "facts": [f.to_dict() for f in
            runtime.pipeline.store.as_of(scope, valid_at=valid_at, known_at=known_at)]}

    @mcp.tool()
    async def ask_knowledge(request: ChatRequest) -> dict:
        """Answer from scoped facts and explicitly selected IQ sources, with citations and availability."""
        principal, token = caller()
        clients = runtime.iq_clients(token, request)
        try:
            answer = await runtime.chat.answer(principal, request, **clients)
            return answer.model_dump()
        finally:
            if clients.get("web_iq"):
                clients["web_iq"].close()

    @mcp.tool()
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
    server = build_server(create_runtime(args.project, args.data, live=args.live), host=args.host, port=args.port)
    server.run(transport=args.transport)


if __name__ == "__main__":
    main()
