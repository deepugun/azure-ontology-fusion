# Enterprise engineering review — 2026-11-21

## Scope and evidence

This review covers the local corpus-discovery extension and its integration into the existing Azure Ontology Fusion source tree. It does **not** certify the overall application for production. No live Microsoft Foundry, Fabric, Azure SQL, Work IQ, or Web IQ endpoints were exercised. No infrastructure code was introduced.

## Problem and design decision

The existing corpus discovery service accepted invalid resource budgets and could send an unexpectedly large individual document to the model as long as the overall corpus budget was not exceeded. It also did not enforce a bound on the number of candidate concepts returned per source. These limits matter for cost control, predictable execution, and model-output abuse resistance.

**Decision:** retain the existing `DiscoveryConfig` and synchronous orchestration; add positive-budget validation, a per-document character limit, and a per-document candidate limit. Do not add another framework, queue, or model client. Validate document sizes before invoking the model and candidate counts before aggregation. The candidate limit is a post-inference safety bound, not a guarantee of bounded model generation; deployment model token limits must still be configured.

## Execution and trust boundaries

1. An authorized caller selects a bounded set of Markdown sources and an approved ontology TTL.
2. `discover_ontology_from_corpus` validates source IDs, nonempty content, count and character budgets.
3. `discover_corpus` asks the configured structured-output model for ontology proposals and verifies exact source quote offsets.
4. The caller rejects sources with too many distinct proposed concepts.
5. Same-IRI, incompatible signatures become conflicts; matching signatures consolidate evidence.
6. New concepts produce **proposed** TTL only; no approved ontology or canonical fact is mutated.
7. Human review and the existing release process are required before new vocabulary is authoritative.

## Important limitations and follow-up work

- Discovery uses a single synthetic insurance submission in tests. Corpus-wide precision/recall is not measured.
- Source-level character and candidate limits are enforced; runtime timeouts and output token limits belong to the model adapter and should be independently verified in a live deployment.
- Tenant/knowledge-base authorization is an upstream application boundary, not an argument to this pure discovery function. Verify the complete authorized API/worker path in live acceptance.
- The same-IRI matching logic is intentionally strict; semantic synonym matching requires a reviewed alignment proposal.
- The full verification suite is blocked in this runtime by missing optional dependencies (`mcp`, `pyshacl`, Azure SDK modules, and `ruff`). No full-suite pass is claimed.
- GitHub remote publication and CI are not verified.

## Local verification record

- `python -m pytest -q tests/test_discovery.py`: **8 passed, 4 subtests passed**.
- `python -m compileall -q src tests scripts notebooks`: **passed**.
- `python -m pytest -q --ignore=tests/test_mcp.py`: **100 passed, 24 failed, 11 subtests passed**; failures were missing optional dependencies in this environment, not validated application defects.
- Full pytest collection: blocked by missing `mcp`.
- Ruff: not installed; not run.
- `python -m ontology_fusion.cli demo`: not runnable from an uninstalled source tree without configuring `PYTHONPATH` or installing the package; no success claimed.

## Reproducible verification in a clean environment

Use the repository's documented pinned dependency installation procedure. Then run:

```bash
python scripts/verify.py --output .local/verification-engineering-review
```

Review the generated `report.json` and each check log; never promote the branch while checks fail. Live acceptance is documented in `docs/LIVE_ACCEPTANCE.md`.

## Developer reading order

`README.md` → `docs/ARCHITECTURE.md` → `docs/CAPABILITIES.md` → `src/ontology_fusion/discovery.py` → `src/ontology_fusion/extraction.py` → `tests/test_discovery.py` → `docs/COMPETITIVE_ONBOARDING.md`.
