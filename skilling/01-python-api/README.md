# 01 — Python, FastAPI, Pydantic, HTTPX, and contracts

## Mechanism

Python coordinates document processing, semantic validation, and service calls. FastAPI exposes the application to a browser or another service. Pydantic validates typed request and response objects. HTTPX provides bounded HTTP calls and a mock transport for deterministic adapter tests. JSON Schema defines the shape requested from the extraction model.

The key boundary is **data validation versus authorization**. A well-formed request containing a tenant ID does not grant access to that tenant. Authentication establishes the principal; application policy decides the allowed scope; Pydantic then validates the operation's data.

Prefer explicit models, closed objects where appropriate, bounded strings/lists, timezone-aware timestamps, and decimal representations for money. `float` is unsuitable when a monetary amount must round-trip exactly. At boundaries, report a structured error rather than returning a partly interpreted payload.

## Why this stack; the alternative

Python has mature RDF and AI libraries and makes the one-submission workflow easy to inspect. FastAPI's typed interfaces reduce handwritten serialization. A .NET implementation could fit an enterprise's existing hosting, identity, and SQL conventions better. Choosing Python here does not imply that .NET is less capable; it keeps the semantic and extraction implementation in one language.

Synchronous HTTP calls are straightforward for bounded jobs. If a web endpoint triggers long analysis, enqueue the work instead of holding an HTTP connection indefinitely. An async function does not automatically make a blocking SDK call nonblocking.

## Read the code

Inspect `src/ontology_fusion/contracts.py`, the API module, and `src/ontology_fusion/integrations/`. Uvicorn hosts the ASGI application. Find where dependencies such as the clock, HTTP transport, and token provider are injected. Check the dependency versions in `pyproject.toml`; examples for a different major SDK version may not apply.

## Fifteen-minute exercise

Open the [published OpenAPI contract](../../deploy/apim/openapi.json). Find `POST /ontology/{knowledge_base}/validate` and compare its request schema with the generated draft fields. Use the [API workflow](../../docs/API_WORKFLOW.md) to send the draft to the validator in an authorized test context. Identify the candidate digest, shapes and extraction schema.

Run the scoped authorization cases in the [authoring API tests](../../tests/test_ontology_authoring_api.py). Compare the expected response for an authorized steward, a reader, and a steward with access to another knowledge base. Record the response status and whether the protected operation ran. The [evaluation guide](../../docs/evals/API_EVALUATION.md) shows how to keep and compare observations.

## Check your understanding

Structured output guarantees are about format. They do not guarantee that a model chose the correct policy or quoted a real source. The extraction validator and review workflow must establish those properties.

## Primary references

- [FastAPI tutorial](https://fastapi.tiangolo.com/tutorial/)
- [Pydantic models](https://docs.pydantic.dev/latest/concepts/models/)
- [HTTPX transports](https://www.python-httpx.org/advanced/transports/)
- [JSON Schema learning](https://json-schema.org/learn/getting-started-step-by-step)
- [Python virtual environments](https://docs.python.org/3/library/venv.html)

## Publish the API contract

Run `python scripts/export_openapi.py --check` after installing the project. Schema generation registers FastAPI routes without Azure credentials. A route or schema change requires regenerating the checked-in contract. APIM imports OpenAPI 3.1 with documented limitations. The backend validates requests and authorizes each operation. For MCP, use the SDK discovery endpoint and preserve its authentication challenge through the gateway. Microsoft Learn contracts checked November 22, 2026. [Import restrictions](https://learn.microsoft.com/en-us/azure/api-management/api-management-api-import-restrictions) · [Entra token policy](https://learn.microsoft.com/en-us/azure/api-management/validate-azure-ad-token-policy) · [Deployment procedure](../../docs/APIM_DEPLOYMENT.md)
