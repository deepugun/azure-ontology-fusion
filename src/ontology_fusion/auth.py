"""Entra JWT validation, scoped application roles, and per-user OBO acquisition."""
from __future__ import annotations

import json
import os
import re

import jwt

from .contracts import Principal
from .document_visibility import load_document_access


class EntraVerifier:
    def __init__(self, tenant_id: str, audience: str, grants: dict[str, list[str]], jwks_client=None):
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", tenant_id) or not audience:
            raise ValueError("fixed Entra tenant UUID and API audience are required")
        self.tenant, self.audience, self.grants = tenant_id, audience, grants
        self.issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
        self.jwks = jwks_client or jwt.PyJWKClient(f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys", timeout=10)

    def verify(self, token: str) -> Principal:
        if not token or len(token) > 32000:
            raise PermissionError("missing or oversized API token")
        try:
            key = self.jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=["RS256"], audience=self.audience, issuer=self.issuer,
                                options={"require": ["exp", "iat", "nbf", "tid", "oid", "iss", "aud"]}, leeway=30)
            if claims["tid"] != self.tenant:
                raise ValueError("wrong tenant")
            oid = claims["oid"]
            if not isinstance(oid, str) or not isinstance(claims.get("roles", []), list) or not all(isinstance(r, str) for r in claims.get("roles", [])):
                raise ValueError("invalid identity or roles claim shape")
            return Principal(tenant_id=self.tenant, subject_id=oid, roles=frozenset(claims.get("roles", [])),
                             knowledge_bases=frozenset(self.grants.get(oid, [])))
        except (jwt.PyJWTError, ValueError, KeyError):
            raise PermissionError("API token is invalid or expired") from None


def restrict_to_release(principal: Principal, knowledge_base: str | None) -> Principal:
    """Intersect verified KB grants with the KB for which the loaded release was approved."""
    if knowledge_base is None:
        return principal
    if knowledge_base not in principal.knowledge_bases:
        raise PermissionError("principal has no access to the configured ontology release")
    return principal.model_copy(update={"knowledge_bases": frozenset({knowledge_base})})


def verifier_from_env() -> EntraVerifier:
    load_document_access()
    return EntraVerifier(os.environ["ENTRA_TENANT_ID"], os.environ["ENTRA_API_AUDIENCE"],
                         json.loads(os.environ["KNOWLEDGE_ACCESS_JSON"]))


def obo_provider(api_token: str):
    """Exchange an already-validated incoming API token; never pass it downstream."""
    from azure.identity import OnBehalfOfCredential
    credential = OnBehalfOfCredential(tenant_id=os.environ["ENTRA_TENANT_ID"],
        client_id=os.environ["ENTRA_API_CLIENT_ID"], client_secret=os.environ["ENTRA_OBO_CLIENT_SECRET"],
        user_assertion=api_token)
    from .integrations.foundry_iq import SEARCH_SCOPE
    allowed = {SEARCH_SCOPE, "api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask", "https://analysis.windows.net/powerbi/api/.default", "https://api.fabric.microsoft.com/.default"}

    def token(scope: str):
        if scope not in allowed:
            raise PermissionError("downstream scope is not allowed for this OBO flow")
        return credential.get_token(scope).token
    return token


def demo_principal() -> Principal:
    return Principal(tenant_id="demo-tenant", subject_id="synthetic-steward",
                     roles=frozenset({"Knowledge.Read", "Knowledge.Ingest", "Fact.Approver", "Ontology.Steward"}),
                     knowledge_bases=frozenset({"insurance"}))
