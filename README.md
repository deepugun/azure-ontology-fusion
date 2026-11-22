# Azure Ontology Fusion

Generate an ontology from source documents, review it against your existing vocabulary and Fabric definitions, and deploy the approved release with an authenticated API on Azure Container Apps. The service uses the release to ground extraction and stores approved, time-versioned facts in PostgreSQL.

## 1. Discover concepts from your corpus

Use Python 3.12 and a structured-output-capable Azure OpenAI deployment. Install the project from the repository root.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
```

Point `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_DEPLOYMENT` at your deployment. Use managed identity on Azure or set `FUSION_CREDENTIAL_MODE=developer` and `ENTRA_TENANT_ID` for an authorized Azure CLI login. Put the Markdown you want to analyze in a directory and choose a namespace you control.

```bash
ontology-fusion --live discover-corpus \
  --corpus "$CORPUS_DIR" --namespace "$ONTOLOGY_NAMESPACE" \
  --approved-ttl ontology/baseline/ontology.ttl --output build/discovery
```

Inspect `discovery.json` for proposed concepts, source quotes, offsets and conflicts. The command returns a nonzero status when it finds a conflict. Resolve it and repeat discovery before preparing the release.

## 2. Generate and approve a release

The supplied application profile models one policy and one coverage per submission. To extend it, start with that vocabulary and a reviewed field mapping. Include `--fabric-ttl PATH` when you also have an exported Fabric ontology.

```bash
ontology-fusion generate-ontology \
  --discovery build/discovery/discovery.json \
  --base-ttl ontology/baseline/ontology.ttl \
  --profile ontology/baseline/profile.json --output build/candidate
ontology-fusion validate --ontology build/candidate --output build/validated
```

Review the Turtle, field definitions, JSON Schema, SHACL shapes and generation report. Keep the draft report with the release record so reviewers can trace each proposal back to its source. Capture the exact candidate digest shown by `validate`. An authorized steward supplies a review JSON with `candidate_sha256`, `decision` and `rationale`. The release command verifies the steward’s API token and writes the immutable bundle to a new directory.

```bash
ontology-fusion --live release --knowledge-base "$KNOWLEDGE_BASE" \
  --ontology build/candidate --conflicts build/candidate/generation.json \
  --review "$STEWARD_REVIEW_FILE" --output "$RELEASE_DIR"
```

For updates to an existing release, compare the proposed vocabulary and field mappings with the serving bundle before approval. The application reports vocabulary changes, lint findings and their consequences under its supported rules. The steward can bind the review digest to the release decision. You can also start a draft from CSV column metadata. [Change review and tabular generation](docs/ONTOLOGY_CHANGE_REVIEW.md)

## 3. Deploy to Azure

Package the approved release in the Linux image or mount it read-only. Configure managed identity and secrets, then run the preflight against your existing PostgreSQL database. Promote the revision after an authenticated ontology read succeeds. See the [Azure deployment guide](docs/AZURE_DEPLOYMENT.md) for commands, health probes and rollback. The [live acceptance guide](docs/LIVE_ACCEPTANCE.md) continues through ingestion, approval and retrieval.

## How agents use the release

The Azure runtime loads `ontology.ttl` and `profile.json` from `FUSION_ONTOLOGY_DIR` and verifies the approved manifest and generated contracts at startup. Extraction uses the field descriptions and JSON Schema. Chat combines the profile with evidence from scoped reads. An authorized agent can inspect the active version, SHA-256 digest, fields and relationships through the MCP tool `get_ontology` or HTTP `GET /ontology/{knowledge_base}`. Both return the application profile summary. The complete RDF vocabulary is in the release’s Turtle file.

## Application and operations

- [Implemented feature map](docs/FEATURE_CATALOG.md) links each entry point to code and tests.
- [Architecture](docs/ARCHITECTURE.md) describes extraction, review, bitemporal facts and evidence-backed chat.
- [Graph operations](docs/graph/OPERATIONS.md) covers PostgreSQL generations, snapshots and bounded traversal.
- [Configuration](.env.example) lists the environment variables read by the application. [Fabric handoff](docs/FABRIC_HANDOFF.md) covers staging and table promotion.
- [Contributor walkthrough](docs/WALKTHROUGH.md) and [verification](verification/FOLLOW_ALONG_RESULTS.md) cover the regression workflow.
