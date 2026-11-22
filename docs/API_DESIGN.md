# Change the REST API contract

A client consumes the versioned REST surface at `/ontology-fusion/v1`. The checked-in OpenAPI 3.1 file defines the methods, paths, operation IDs, media types, schemas and bearer requirements APIM imports. FastAPI generates that file from the route declarations and Pydantic models. Keep the contract diff, implementation and acceptance evidence together in the pull request. [Published OpenAPI](../deploy/apim/openapi.json) · [Export command](../scripts/export_openapi.py)

## 1. Start with a client decision

Pick one user action and write the request, expected status and observable result first. For example, a document upload accepts source bytes, returns HTTP 202 and a candidate digest, and leaves the candidate available for review. A client can use that digest to approve exactly what the reviewer inspected.

For the operation being changed, identify:

| Decision | What the design specifies |
| --- | --- |
| Identity | Existing operation ID, method and resource path. Capture the minimum role, knowledge-base grant, and any required submission or release scope. |
| Wire format | Request content type, required and optional fields, success code, response media type, and fields a client uses next. Document units, time zones and time coordinates where relevant. |
| State changes | What the caller may read or write, who approves it, what happens on duplicate submission, and how the caller checks the outcome after a timeout. |
| Failure | Include at least one invalid input, denied scope or stale digest with its status and observable effect. |
| Evidence | Identify the fixture, expected citation or stored record, and focused HTTP test that demonstrates the outcome. Tenant-dependent behavior needs a separate live acceptance result. |

Find the existing operation and its response contract before introducing a route. For example, inspect the PDF, Markdown, and binary variants and the 202 response clients receive from an upload.

```bash
jq '.paths["/knowledge/{knowledge_base}/submissions/{submission_id}/documents/{document_id}"].put
    | {operationId,security,requestBody,responses}' deploy/apim/openapi.json
```

## 2. Review the contract diff

Start in the route and model declarations. Give new operations a durable operation ID and preserve the ID when moving or renaming handler code. Regenerate the artifact and review it against the accepted contract before connecting the implementation. The commands below use `origin/main` as the comparison ref. For a release check, use the commit serving the deployed v1 client.

```bash
mkdir -p .local/contracts
git show origin/main:deploy/apim/openapi.json > .local/contracts/accepted.json
python scripts/export_openapi.py
git diff -- deploy/apim/openapi.json
python scripts/export_openapi.py --check --against .local/contracts/accepted.json
```

The check compares the generated artifact byte for byte, detects collisions after APIM normalizes operation IDs, and flags removals or changes to existing routes, IDs, bearer requirements, required request bodies, success statuses and media types. Read the component-schema diff as well. Required query parameters, field types, enum values, authorization semantics, and changes in business behavior can affect clients even when these checks pass. Use an additive change where old clients must continue to work. Coordinate a versioned migration for an incompatible contract.

## 3. Exercise the boundary and the outcome

Reuse the application service that owns the behavior. Keep tenant, role, release and submission checks at the authenticated boundary. Run the focused test for the changed feature and the contract suite.

```bash
python -m pytest -q tests/test_api_compatibility.py tests/test_public_http_contract.py tests/test_apim_rest.py
python scripts/verify.py --output .local/verification-api
```

The HTTP smoke test drives each published operation with an unauthenticated request against a live-mode app with no tenant credentials, stages a real Markdown sample in local replay, and reads a Turtle graph. The packaged-image check compares its own emitted schema to the same artifact. If the feature serves an MCP client, also test the impacted tool arguments, result, permissions and discovery behavior. [REST task walkthrough](API_WORKFLOW.md) · [MCP deployment and checks](APIM_MCP.md)

## 4. Follow the change into a release

Record the commit, image digest, approved ontology digest and contract digest (`sha256sum deploy/apim/openapi.json`). Compare the candidate revision's `/openapi.json` with the accepted file from the trusted operations network. Exercise an authorized request and a denied request. For a new operation, first deploy a compatible backend to every revision that can receive its traffic, then publish the gateway contract and exercise the client through the versioned gateway. When rolling back an additive operation, restore the previous gateway contract before routing to a backend that lacks the operation. [Container revision checks](AZURE_DEPLOYMENT.md) · [REST publishing and rollback](APIM_DEPLOYMENT.md)
