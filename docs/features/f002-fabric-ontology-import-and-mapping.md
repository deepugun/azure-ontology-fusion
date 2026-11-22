# F002 — Fabric ontology import and mapping

Use exported Fabric definitions to compare vocabulary, then stage a structured observation against the approved column mapping. These two operations return different review artifacts.

1. For vocabulary, a steward sends `corpus_ttl` and `fabric_ttl` to `POST /ontology/{kb}/reconcile`. Inspect conflicting definitions and items requiring projection review using complete IRIs. The resulting report can feed draft generation.
2. For data, an ingester sends `snapshot` and `bindings` to `POST /knowledge/{kb}/submissions/{id}/fabric`. The supplied application profile expects one policy/coverage row. Match the tenant, knowledge base, submission and identity mapping. The response contains a staged `run_id`, `candidate_sha256` and `fabric_snapshot_key`.
3. In a configured tenant, the ingester can instead call the sibling `POST …/fabric/read` with `policy_number` and `valid_at` after the policy identity is approved for that submission. This reads the configured Fabric view using operator-supplied bindings. Inspect the returned candidate, then send its exact digest to fact review. [Submission API](../API_WORKFLOW.md)

**Validation.** Compare the candidate’s value and evidence locator with the source row. Operational tests cover the approved-identity prerequisite and source scope. Real Fabric acceptance also exercises the driver's authentication, view permissions and actual data mapping. [Operational tests](../../tests/test_operational_api.py) · [Fabric handoff](../FABRIC_HANDOFF.md)
