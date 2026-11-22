# Review an ontology change before an Azure release

Compare the proposed vocabulary and field mappings with the serving Azure revision before approving a change. The Python application generates the review, records the rules it used and checks the evidence again when the steward releases the candidate. Run the commands on the release build agent using the same application version throughout.

For normal operation against a serving instance, follow the [HTTP discovery and release workflow](API_WORKFLOW.md). The commands below support release build agents and initial bootstrap.

For the first serving revision, generate a candidate using a reviewed profile and the source-controlled vocabulary. Validate its digest, resolve all generation conflicts, then use `ontology-fusion --live release` with an authenticated steward decision and the generated conflicts report. Package the resulting five release files in the initial revision. Subsequent HTTP reviews compare against that serving release.

## 1. Prepare the inputs

Set `BASE_DIR` to the serving release directory, `CANDIDATE_DIR` to the output of `generate-ontology`, and `REVIEW_DIR` and `RELEASE_DIR` to new output paths. Both input bundles need `ontology.ttl` and `profile.json`. Retain the candidate's `generation.json` for the conflicts check. Version 2 compares the canonical RDF graph parsed by the application. Turtle formatting and whitespace may vary without changing that graph. Use absolute IRIs or an explicit `@base` so names resolve consistently on each build agent.

On a build agent, install the application from the repository root with Python 3.12. The release image includes the same review code.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m pip install --no-deps --no-build-isolation -e .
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

Run the first command, retain its `change_review_sha256` in the build record and set `REVIEW_SHA` to that recorded value for verification.

```bash
ontology-fusion review-change --base "$BASE_DIR" --candidate "$CANDIDATE_DIR" --output "$REVIEW_DIR"
ontology-fusion verify-change --base "$BASE_DIR" --candidate "$CANDIDATE_DIR" \
  --review-dir "$REVIEW_DIR" --expected-sha256 "$REVIEW_SHA"
```

| Evidence | What to inspect |
| --- | --- |
| Candidate quality | In `change-review.json`, inspect `quality.validation` and `quality.lint`. Check named classes for missing labels or descriptions and declared datatype or object properties for missing domains or ranges. Each advisory finding identifies the affected term and rule. |
| Vocabulary and change plan | Inspect added and removed terms and asserted triples. Look for changes in the conclusions that can be drawn using names from the serving ontology. For example, changing a property's domain can change the inferred type of every subject that uses it. |
| Rule coverage | The plan uses six RDFS rules plus named class and property equivalence, inverse properties, symmetric properties and transitive properties. Inspect `plan.raw.unassessed_owl` for constructs that need manual interpretation. If the planner cannot match anonymous structures within its comparison budget, it marks the result undecided and reports the named changes it could compare. |
| Derivation evidence | Under `certificate/`, inspect `assertions.jsonl`, `derivations.jsonl` and `manifest.json`. The checker matches the assertions to the candidate and checks each recorded step against its premises. |
| Extraction contract | Review the before and after field mappings in `profile_changes` alongside the generated JSON Schema and SHACL. Changing a field mapping can change extraction even if the vocabulary stays the same. |

The witness covers six `fusion-rdfs/1` rules. They propagate subclass and subproperty links transitively, inherit type along subclass links, propagate assertions along subproperty links, and apply domain and range declarations to resources. The checker also confirms the candidate and recorded derivations contain every conclusion required by those rules. The limits are 10,000 asserted plus derived triples, 500,000 rule matches and 8 MiB per witness data file. The review input limit is 5 MB of Turtle per ontology.

Compare the emitted evidence digest with the trusted build record. `verify-change` checks the exact base and candidate bundles and replays the review. A successful replay establishes that the findings are reproducible. Business compatibility, application behavior and implications outside the supported rules still need review.

**Earlier review packages.** Previously published releases remain valid. For a candidate with a v1 review, run a fresh review using the original base and candidate. Have the steward approve the resulting v2 digest. Retain the old evidence with the release it supported.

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
