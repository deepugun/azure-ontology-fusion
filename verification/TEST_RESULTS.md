# Executed verification — November 21, 2026

The application was installed in a new Python 3.12.14 virtual environment from the hashed `requirements.lock`, then installed as an editable package without dependency resolution or build isolation. All records below describe actual execution in this workspace.

## Results

| Check | Result |
| --- | --- |
| Complete pytest suite | **122 passed**, plus **7 JWT subtests passed**; no failures, errors, or skipped tests |
| Ruff | Passed |
| Python compilation | Passed for source, tests, scripts and notebook |
| Wheel package build | Passed |
| Full local demonstration | Passed using exactly **one synthetic submission** |
| Local Uvicorn HTTP smoke | Health, context, HTML and cited chat returned successfully; corrected value 3000000 verified |
| Browser JavaScript syntax | Passed `node --check` |
| Documentation relative links | No broken file links |
| Sample PDF | Generated from the same Markdown; rendered and visually inspected |
| Remote GitHub Actions | **Not run**; workflow configuration included |
| Live Azure/Fabric/Microsoft 365/Web IQ | **Not run**; tenant endpoints and authenticated access were not supplied |

The JUnit aggregate contains 129 cases because it includes the seven JWT subtests. `results.json`, `junit.xml`, and `pytest.log.txt` retain machine-readable or detailed evidence. Twenty upstream warnings were emitted, principally deprecation/compatibility warnings in Starlette, RDFLib and MCP/Pydantic settings. They were not suppressed and did not fail the suite.

## What the one-submission rehearsal proves

The source is `submission-001`, policy `GL-2026-001`, represented as a Markdown document, an equivalent PDF, and one paired synthetic Fabric row. The deterministic offline model replays expected fields; it is not a live model accuracy evaluation.

The actual pipeline produced eight field facts, three entity-type facts and two relationship facts in its first approval. The Fabric approval added corroborating provenance under the same entity and predicate identifiers. A separately reviewed endorsement correction preserved historical knowledge and produced 28 total fact versions. The final projected snapshot contains 348 RDF triples including ontology, facts and provenance; this is not a count of business entities.

| Valid date | Known date | Each-occurrence limit |
| --- | --- | --- |
| 2026-08-01 | 2026-11-10 | 2000000 USD |
| 2026-08-01 | 2026-11-20 | 3000000 USD |
| 2026-03-01 | 2026-11-20 | 2000000 USD |

The feedback item remained review-only until a reviewer approved its source-backed correction; a separate immutable resolution record then closed the loop. The original feedback and earlier facts remain auditable.

## Coverage boundaries

Tests exercise actual local RDF/SHACL validation, SQLite transactions and concurrency, half-open interval splitting, atomic batch/outbox writes, immutable archive behavior, role/scope checks, RSA JWT signatures, FastAPI requests and MCP SDK client/server initialization/tool calls. They inject malformed evidence, stale reviews, namespace collisions, tampered digests, wrong scopes, model refusals/truncation, fabricated citations, broker failures and duplicate deliveries.

The Azure HTTP/SDK tests use injected boundaries. They verify current request contracts and failure handling, including analyzer lifecycle, Azure OpenAI v1 structured outputs, Blob/OneLake immutability, SQL token/parameter handling, Work IQ vendor payload parsing, Web IQ search, MCP tool discovery and Service Bus settlement. All 18 application CLI subcommands have help/wiring checks; local commands execute their real paths and cloud commands exercise injected service boundaries.

The Fabric notebook's pure transformation and CLI were executed. Its Spark/Delta write branch, Azure SQL DDL, actual database locking behavior, real broker transport, hosted OAuth metadata, external permissions and telemetry delivery still require the same-sample tenant run in `docs/LIVE_ACCEPTANCE.md`. No browser visual assertion was made for the application UI; the HTML/HTTP path and JavaScript syntax were checked.

## Reproduce

From the repository root after the locked install:

```bash
python scripts/verify.py --output .local/verification-new
```

Use a fresh output folder for a new demonstration. A completed demo report is intentionally reused on a repeated `demo` invocation; report reuse is not a fresh execution. A single sample verifies these implementation paths, not broad corpus accuracy, production load or enterprise certification.
