# Set document visibility for a submission

Use this control when two people with access to the same knowledge base have different rights to submission documents. It applies to the application’s REST API, MCP tools and authenticated CLI. The data owner approves the grants. The platform owner deploys and tests them.

## 1. Inventory the protected submission

Record the fixed Entra tenant ID, release knowledge base, submission ID, **every** source document ID in that submission (including archived runs), and the Entra object IDs allowed to see each source. A document ID covers all its revisions. An explicit submission grant conveys access to combined historical data, including old runs, mixed-source receipts, and approved Fabric evidence. Give that grant only to principals authorized for the entire history. Keep the IDs of withdrawn documents in the inventory with empty or reduced reader lists.

## 2. Write the trusted file

This example has two reader identities. The first can verify an original citation from the application form. The second can also see the endorsement and is eligible for combined results. Replace the example values with the reviewed inventory.

```json
{
  "version": 1,
  "submissions": [
    {
      "tenant_id": "11111111-1111-1111-1111-111111111111",
      "knowledge_base": "insurance",
      "submission_id": "submission-001",
      "submission_readers": ["33333333-3333-3333-3333-333333333333"],
      "documents": {
        "application": [
          "22222222-2222-2222-2222-222222222222",
          "33333333-3333-3333-3333-333333333333"
        ],
        "endorsement": ["33333333-3333-3333-3333-333333333333"]
      }
    }
  ]
}
```

Use UTF-8 JSON up to 1 MiB. The policy accepts named Entra object IDs. Empty reader lists grant access to nobody. Unlisted submissions deny all scoped operations. New document uploads require their ID in the policy. Omitting an identity from `submission_readers` keeps it from aggregate data even when it can verify every listed document individually. Ordinary role, KB and release checks still apply.

| Operation | Additional authorization with the file enabled |
|---|---|
| Pinned citation from an original extraction | Reader appears on the archived source document. The service verifies the candidate digest and Markdown span before returning the bounded excerpt. An inaccessible run returns the same missing-run response as an unknown run for a partial reader. |
| Facts, search, graph, history, aggregate answers and full archived candidates | Caller appears in `submission_readers` and on every document in the submission. Partial readers receive access denied for the entire result. |
| Upload, cache replay, review, corrections, retractions, feedback, decisions, Fabric attachment and projection | Same complete visibility check plus the operation’s normal role. An upload also requires its own document ID in the file. |
| Shared ontology vocabulary and KB-level authoring metadata | Existing release, KB and role checks apply. These have no submission source identity. |

## 3. Mount and validate

Mount the operator-controlled file read-only in every API, MCP and privileged worker instance. Set `FUSION_DOCUMENT_ACCESS_FILE` to its absolute path. Protect the parent directory, deployment environment and update channel against writes by application users. Keep source access receipts with the deployment record. For a confidential rollout, populate and distribute the complete inventory before routing traffic or ingesting documents.

Run this in the installed application environment with the same mount and environment as the service. A zero exit confirms that a configured file parses.

```sh
python -c 'from ontology_fusion.document_visibility import load_document_access; assert load_document_access() is not None'
```

The live verifier validates the configured file at startup. Scoped authorization rereads it on each check. Missing, unreadable, oversized or invalid configured files deny scoped operations. Leaving the environment variable **unset** selects the existing tenant, KB and role model. Deployments requiring source-specific protection must set and verify it in every instance. Directory-wide identity changes and `KNOWLEDGE_ACCESS_JSON` changes have separate token and process lifecycles.

## 4. Test and revoke

1. Run `python -m pytest -q tests/test_document_visibility.py` locally. The fixture stages two source documents from the synthetic submission and authenticates two signed test identities through the API verifier.
2. At the target gateway, use approved synthetic records and two test identities. Capture a pinned candidate digest, run ID and citation indexes with the fully authorized identity. Confirm each expected citation result. Confirm that a partial reader receives 403 from a full candidate, graph and chat and an error from MCP fact retrieval. Inspect gateway inheritance to ensure authenticated responses and MCP tools bypass shared response caches.
3. Revoke the identity on the document. For permanent loss of combined access, remove the same ID from `submission_readers`. Atomically replace the file at the configured path on every replica or roll out an updated read-only mount. Keep the variable set. Verify every serving revision reads the new bytes. A replica retaining an old mount continues enforcing the old grants.
4. Repeat the archived-citation, cached-candidate, chat and MCP checks with the **same valid token**. Record UTC time, policy digest, revisions, test results and approver in the tenant acceptance evidence. Stop promotion if a revoked source is still visible in any replica or gateway cache.

Requests already authorized can finish. Previously downloaded content remains with its recipient. Each worker invocation requires its own authorized principal. The projection worker checks the configured scope and current grants before each message. Stop active jobs when immediate operational cut-off is required. Direct PostgreSQL, Blob/ADLS, Fabric, OneLake, delegated IQ and warehouse access have their own authorization and retention controls. Limit direct storage access to approved workloads and administrators.

Offline regression evidence, 2026-11-23 UTC, covers signed test tokens, two document grants, aggregate denials, archived citations, and revocation within an active MCP client session. The target-tenant check in steps 2–4 requires the deployed grants and gateway.
