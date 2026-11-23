# F0062 qualification of one positive RDF join

This operator experiment tests whether the application can derive a statement from two approved facts and explain which versions support it. A policy linked to a coverage explicitly labeled `"General Liability"^^xsd:string` yields a `urn:ontology-fusion:qualification:hasGeneralLiabilityCoverage` link to that same coverage. The derived predicate belongs to the experiment. The evaluator returns a report without publishing the conclusion to the ontology, fact store or graph.

## Run the synthetic qualification

From the repository root, activate the installed application environment and run the existing synthetic replay. Choose a fresh data directory for the replay or point the qualification directly at a previous replay.

```bash
ontology-fusion demo --output .local/f0062-demo
python verification/nebula/qualify_positive_join.py \
  --data .local/f0062-demo --knowledge-base insurance --submission-id submission-001 \
  --valid-at 2026-08-01T00:00:00Z --known-at 2026-11-20T00:00:00Z \
  --rule-sha256 0b57686f00f5bfc1a656b90d4bc0a67aa8f91dc14599181ca88dd57a2464cf4f \
  > .local/f0062-demo/positive-join.json
python -m pytest -q tests/test_positive_join_qualification.py
```

The saved synthetic result from 2026-11-23 UTC contains two approved RDF triples and one conclusion. Each premise includes its canonical version ID. The report binds the rule, tenant/KB/submission, both times and serving ontology to reproducible digests. A fresh replay assigns its own canonical version IDs. The regression withdraws the coverage relationship through the review API, checks for zero conclusions at the new recorded time and reproduces the earlier conclusion at the old recorded time. [Recorded example](positive_join_result.json) · [Regression](../../tests/test_positive_join_qualification.py)

## Scope and interpretation

The command uses the existing submission visibility and `Knowledge.Read` checks and calls the bounded canonical `as_of_predicates` reader with exactly the two body predicates. The local replay uses the synthetic principal. An operator choosing `--live` supplies the existing release, database and Entra configuration and a verified `ENTRA_API_BEARER_TOKEN`. The data directory then serves as the runtime work directory. Reports contain scoped entity IRIs and version IDs, so retain a tenant report in an approved location. Tenant execution remains unverified.

The RDF input consists of evidence-bearing, unqualified assertions from the serving profile version with the expected relationship and literal types. Positive matching uses exact RDF terms and shared variable bindings. Head variables must occur in the rule body. The rule is compiled into the operator script. Its digest must match the caller’s pin. The command accepts no external rule text or imports.

The store enforces 200 input rows and 512 KiB of canonical payload. The evaluator permits 128 matched body rows across both join steps and 32 derived triples. Exceeding a bound produces `resource_limit` and exit code 2, with no partial conclusion. Unsupported rule pins and incompatible profiles produce `unsupported_rule` and exit code 2. A complete evaluation with no supporting join produces `evaluated` and an empty `derived` list. Permission denial returns exit code 3. Recursion, negation, general OWL-DL entailment and provider integration remain outside this qualification.
