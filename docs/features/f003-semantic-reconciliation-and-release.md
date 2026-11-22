# F003 — Semantic reconciliation and release

Publish an immutable, steward-approved release that records the exact vocabulary and extraction contract reviewed.

1. A steward calls `POST /ontology/{kb}/generate` with a discovery report and, when changing mappings, the reviewed profile. Keep `draft_sha256`, resolve generation conflicts and call `POST /ontology/{kb}/validate` with the returned `ontology_ttl` and `profile`. Inspect the extraction schema, SHACL shapes and candidate digest.
2. Call `POST /ontology/{kb}/review-change` with the draft digest. Review the vocabulary and profile changes, quality findings and derivation evidence. Send the draft and change-review digests to `POST /ontology/{kb}/verify-change` and check `verified`.
3. After the steward decides, call `POST /ontology/{kb}/release` with the draft digest and an approval containing `decision`, `rationale`, `candidate_sha256` and `change_review_sha256`. HTTP 201 returns the manifest, archive key and five release files. Use the deployment process to promote them, then compare `GET /ontology/{kb}` on the serving revision with the approved digest. [Executable API workflow](../API_WORKFLOW.md) · [Deployment](../AZURE_DEPLOYMENT.md)

**Validation.** Review generation, verification and release operate relative to the serving base. Repeat review after changing that base or candidate. Tests check invalid digests, replay and scoped release access. [Release tests](../../tests/test_ontology_release_api.py) · [Evidence scope](../ONTOLOGY_CHANGE_REVIEW.md) · [Evaluation workflow](../evals/API_EVALUATION.md)
