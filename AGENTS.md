# Maintaining Ontology Fusion

Read README.md, docs/ARCHITECTURE.md, docs/CAPABILITIES.md and docs/DECISIONS.md before changing a flow. This repository contains application code for existing Azure/Fabric services; infrastructure provisioning is outside its scope.

Preserve these invariants:

- Keep ontology definitions, extraction observations, approved facts, graph projections, and retrieved external evidence distinct.
- Require approval of exact candidate/ontology digests through authenticated roles. Chat feedback cannot directly publish facts or vocabulary.
- Preserve business and recorded time, half-open interval semantics, revision checks, command-payload idempotency, and atomic batch/outbox writes.
- Enforce tenant, knowledge-base and submission scope at every entry point. Keep delegated IQ credentials request-scoped and exchange API tokens through OBO.
- Preserve full RDF IRIs. Do not infer equivalence from local names or silently discard unsupported semantic constructs.
- Ground fields with exact source spans. Do not fill missing evidence with model guesses or silently truncate a document.
- Treat graph and search outputs as derived views. Never query the union of history as current truth.
- Keep Web IQ excerpts transient and send only the separately supplied public query.

Use the existing single synthetic submission and its PDF/Markdown/Fabric representations for the first regression run. Fault injection and temporal variants do not require additional sample submissions. Run `python scripts/verify.py --output .local/verification-<change>` and record the actual result. Cloud adapter mocks are not evidence of a live tenant test.

For changing Microsoft services, verify official Learn/SDK contracts, record source URLs and verification dates, and update the relevant skilling module. Dependency upgrades must update requirements.lock and pass the same gate in a clean environment. Do not copy APIs from an unpinned upstream SDK major version.

Future scheduled research belongs in reviewable pull requests, as described in docs/DOT_MAINTENANCE.md. No scheduled process is enabled by the presence of this file.

## Code clarity

Keep straightforward logic in the existing module. Comment on permission boundaries, data destinations and reasons for non-obvious behavior. Update those comments when the behavior changes.

## Engineering delivery contract

Before substantial changes, inspect relevant code and tests, write a short plan, and favor the smallest cohesive implementation. Record architectural decisions when changing a trust boundary, data authority, or operational topology. Do not introduce a new dependency without a compatibility, security, and maintenance rationale. Every final delivery report must distinguish implemented behavior, key files, design choices, end-to-end flow, build/run/debug commands, checks actually executed, and known limitations. Never claim local mocks establish live cloud readiness. See `docs/ENGINEERING_REVIEW.md` for the latest focused audit.

## Step-by-step delivery

1. Start a client-facing change with the REST or MCP contract, caller role, scope, expected success and failure behavior.
2. Implement the smallest compatible change. Update the versioned contract and test the public entry point.
3. Run the relevant quality and defensive cases, then the repository verification gate. Record live tenant checks separately.
4. Update affected feature guides, operator procedures and skilling pages in the same PR. Write procedures in execution order, with prerequisites, an observable result and where to investigate a failure. Preserve dated verification records.
5. Report what passed, what failed and which deployment or human review steps remain open. [API design](docs/API_DESIGN.md) · [Evaluation workflow](docs/evals/API_EVALUATION.md)
