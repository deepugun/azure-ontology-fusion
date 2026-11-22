# Azure Ontology Fusion

Follow one insurance submission from source evidence through ontology-guided extraction, human review, historical facts, and cited answers. The local demo uses synthetic data and requires Python 3.12 or later. Allow network access for the initial dependency install.

## 1. Install from the repository root

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.

## 2. Replay one submission

```bash
ontology-fusion demo --output .local/demo
ontology-fusion --data .local/demo serve --port 8000
```

Open the [chatbot](http://127.0.0.1:8000) or [API explorer](http://127.0.0.1:8000/docs). Ask “What is the each occurrence limit?” for `insurance` / `submission-001`. The dates in the next table are UTC. Use the exact times shown in the [walkthrough](docs/WALKTHROUGH.md) for API requests.

| Business date | Knowledge date | Approved limit |
| --- | --- | --- |
| August 1, 2026 | November 10, 2026 | USD 2 million |
| August 1, 2026 | November 20, 2026 | USD 3 million |
| March 1, 2026 | November 20, 2026 | USD 2 million |

The E-01 endorsement took effect on July 1 and the reviewed correction was recorded November 15. Compare the source quote in [the example submission](examples/submission/submission.md) with the citations in `.local/demo/chat-before.json` and `.local/demo/chat-after.json`. The local server binds to loopback and uses a synthetic principal. Choose a fresh output directory to replay the demo after an edit.

## 3. Change one thing and verify

Follow [the walkthrough](docs/WALKTHROUGH.md) to inspect the staged candidate, review digest, approved facts, feedback and graph. Start with a change to the question or query dates. Move on to a profile, mapping or extraction change once you can explain the output.

```bash
python scripts/verify.py --output .local/verification
```

The gate runs lint, compilation, pytest, wheel build and a fresh replay. Look in `.local/verification/report.json` for the result and the path to the replay.

## Go deeper

- [Implemented features and code map](docs/FEATURE_CATALOG.md) links runtime entry points to implementation and tests.
- [Architecture](docs/ARCHITECTURE.md), [decisions](docs/DECISIONS.md), and [skilling modules](skilling/README.md) explain the design.
- [Local PostgreSQL rehearsal](docs/WALKTHROUGH.md#4-move-the-same-submission-to-postgresql) exercises the live backend's canonical storage and graph on a disposable database.
- [Live acceptance](docs/LIVE_ACCEPTANCE.md), [PostgreSQL setup](docs/POSTGRESQL_ONLY.md), [environment variables](.env.example), and [Fabric handoff](docs/FABRIC_HANDOFF.md) cover integration with existing resources. The application reads the process environment. The supplied extraction profile handles one policy and one coverage per submission.
- [Capability boundaries](docs/CAPABILITIES.md) and [verification results](verification/FOLLOW_ALONG_RESULTS.md) describe the observed test coverage and tenant checks still needed.
