# Review an ontology change before an Azure release

Run the comparison on the release build agent after generating the candidate and before packaging the Container App image. Use the exact ontology and extraction profile from the serving revision as the base. A steward can then answer two questions separately. What changed in the vocabulary and its consequences? Can this application extract, validate and serve the new profile?

## 1. Prepare the inputs

Set `BASE_DIR` to the serving release directory, `CANDIDATE_DIR` to the output of `generate-ontology`, and `REVIEW_DIR` and `RELEASE_DIR` to new output paths. Both input bundles need `ontology.ttl` and `profile.json`. Retain the candidate's `generation.json` for the conflicts check.

The application image includes Open Ontologies **v2.1.0** and its matching Lean checker. For a separate Linux x86-64 build agent, install the pinned pair using Python 3.12. The installer checks both asset hashes. [Release and checksums](https://github.com/fabio-rovai/open-ontologies/releases/tag/v2.1.0)

```bash
python scripts/install_open_ontologies.py --prefix "$PWD/.local/open-ontologies"
export OPEN_ONTOLOGIES_BIN_DIR="$PWD/.local/open-ontologies/bin"
```

**Optional CSV input.** For a table export, infer a draft vocabulary before generating the candidate. Choose a namespace you own and a class name appropriate to the table.

```bash
ontology-fusion discover-table --csv "$TABLE_CSV" --namespace "$ONTOLOGY_NAMESPACE" \
  --class-name "$TABLE_CLASS" --output "$TABLE_DRAFT"
ontology-fusion generate-ontology --discovery "$TABLE_DRAFT/ontology.ttl" \
  --base-ttl "$BASE_DIR/ontology.ttl" --profile "$REVIEWED_PROFILE" --output "$CANDIDATE_DIR"
```

Inspect the column types, blanks and source-file hash in `columns.json`. The draft describes a class and column properties. Review ambiguous types, identifiers and relationships with the source owner and supply the mapping the application needs. Row values stay out of the draft.

## 2. Compare and reproduce

```bash
ontology-fusion review-change --base "$BASE_DIR" --candidate "$CANDIDATE_DIR" --output "$REVIEW_DIR"
ontology-fusion verify-change --base "$BASE_DIR" --candidate "$CANDIDATE_DIR" --review-dir "$REVIEW_DIR"
```

| Evidence | What to inspect |
| --- | --- |
| Candidate quality | In `change-review.json`, inspect `quality.validation` and `quality.lint`. Check the entity, rule and severity for each editorial finding. Syntax acceptance alone says little about business meaning. |
| Vocabulary and change plan | Review added or removed classes, properties and triples. Examine new conclusions about terms already used in the serving ontology. An intentional change to an old term needs a business explanation. |
| Rule-table verdict | The plan measures consequences under the engine's configured rules. Its coverage is limited to that rule table and the terms examined. A broader OWL compatibility or logical conservativity claim requires separate evidence. |
| Candidate RDFS certificate | The Lean checker tests the exported derivation witness against the candidate's assertions. Verification binds the witness to the candidate and checks its reproducibility. The certificate covers those RDFS inferences. |
| Extraction contract | Review changes to `profile.json`, generated JSON Schema and SHACL with the extraction owner. A changed field binding can affect the application even when the Turtle is identical. |

The `certificate/` directory contains the asserted triples, derivation steps, scope and checksums. Certificate generation requires a nonempty ontology and allows up to 10,000 asserted plus derived triples. The parser also enforces a 5 MB candidate input budget.

The evidence digest identifies the exact review used for approval. Compare the emitted digest with the trusted build record. Verification reruns the quality checks and compares the plan metrics. Raw plan telemetry is retained as observed and covered by the steward’s digest. The separate Lean check applies to the RDFS witness. Treat a failed verification as an invalid review package and regenerate it from the original inputs. Investigate reported semantic changes even when verification succeeds. [Rule-table semantics](https://github.com/fabio-rovai/open-ontologies/blob/v2.1.0/docs/modules-and-conservativity.md) · [Certificate scope](https://github.com/fabio-rovai/open-ontologies/blob/v2.1.0/docs/lean-certificates.md)

## 3. Approve the reviewed candidate

The authenticated steward needs the `Ontology.Steward` role and a grant for `KNOWLEDGE_BASE`. In `STEWARD_REVIEW_FILE`, record the candidate bundle digest as `candidate_sha256`, the verified evidence digest as `change_review_sha256`, `decision` as `approve`, and a `rationale` that explains the decision. These values bind approval to the candidate and this particular comparison.

```bash
ontology-fusion --live release --knowledge-base "$KNOWLEDGE_BASE" \
  --ontology "$CANDIDATE_DIR" --conflicts "$CANDIDATE_DIR/generation.json" \
  --base "$BASE_DIR" --change-review "$REVIEW_DIR" \
  --review "$STEWARD_REVIEW_FILE" --output "$RELEASE_DIR"
```

Keep the base, candidate, review directory, steward decision and released manifest together in the access-controlled release record. Package the approved bundle in the revision image. Check the authenticated ontology digest at the candidate revision hostname, then exercise extraction and graph reads before changing traffic. [Azure build, rollout and acceptance](AZURE_DEPLOYMENT.md)

## 4. Roll back a serving revision

Restore the previous named revision's traffic weights and check its ontology digest through the application hostname. Retain both releases and their review evidence. Existing PostgreSQL facts, archived extractions and approved corrections keep their own histories. Review data corrections separately if the candidate served writes. [Traffic rollback](AZURE_DEPLOYMENT.md#6-promote-or-roll-back)

## Verification

The integration was exercised on November 22, 2026 with the pinned Linux binaries. The repository gate passed 271 tests and 11 subtests against PostgreSQL 16. A network-disabled, non-root container generated a candidate from a CSV schema, reviewed it against the baseline and verified the same review digest. A separate regression changed the review after approval and confirmed the release was rejected. Azure tenant rollout remains a separate acceptance step.
