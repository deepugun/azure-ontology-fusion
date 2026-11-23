# 10 — Entra identity, OBO, roles, and Key Vault

## Mechanism

Authentication answers who is calling. Authorization answers what that caller may do. Both are required. A token with a valid signature but the wrong audience must be rejected. A caller who can read a submission must not automatically gain ontology-release or fact-approval privileges.

Use workload/managed identity for supported background Azure operations. For Work IQ and the current Fabric MCP paths, preserve delegated user identity. A middle-tier API obtains a downstream token for the correct resource using an approved delegation flow; it must not pass its own incoming token to a different audience.

Entra's on-behalf-of flow exchanges a user assertion for a downstream delegated token. It does not turn an app-only managed identity into a user. Tenant consent, scopes, conditional access, and downstream service support still apply. Browser clients should never receive service credentials.

Key Vault is the place for secrets that remain necessary, such as a configured confidential-client credential or an evaluation API key. Managed identity can reduce the number of secrets. Do not use Key Vault as a justification to distribute secrets to the frontend or write them to logs.

## Why these choices; the alternative

Entra lets the application use enterprise identity and distinct service roles. A single shared API key is easier for a disposable local demo but weakens per-user accountability and downstream permission trimming. The local development identity is explicitly a development mode; it must not become the production authentication fallback when configuration is missing.

## Read the code

Inspect `auth.py`, principal/scoping objects in `contracts.py`, review checks, and downstream token providers. PyJWT validates JWTs with cryptographic keys from the fixed tenant's JWKS endpoint. `runtime.py` selects managed identity by default or an explicit tenant-bound Azure CLI credential in developer mode. Locate issuer/audience configuration and role enforcement. Verify that request-body tenant IDs cannot override the authenticated principal.

## Fifteen-minute exercise

Run authorization tests for reader, reviewer, and ontology steward. Try a valid-looking request in another scope and an expired/wrong-audience token through the test seam. List which dependencies can use app identity and which need delegated identity. Do not substitute a broad service account when a delegated integration fails.

## Check a document revocation

Run `python -m pytest -q tests/test_document_visibility.py` from the repository root. Follow a signed reader who can verify a citation from one document and a second reader who can see both documents in the submission. Observe the denied aggregate and the effect of replacing the grants file while the clients and tokens stay active. [Document visibility runbook](../../docs/DOCUMENT_VISIBILITY.md)

## Primary references

- [Azure Identity for Python](https://learn.microsoft.com/en-us/azure/developer/python/sdk/authentication/overview)
- [Entra OBO flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-on-behalf-of-flow)
- [Validate access tokens](https://learn.microsoft.com/en-us/entra/identity-platform/access-tokens)
- [Key Vault Python quickstart](https://learn.microsoft.com/en-us/azure/key-vault/secrets/quick-create-python)
- [Work IQ permissions](https://learn.microsoft.com/en-us/microsoft-365/copilot/extensibility/work-iq/permissions)
