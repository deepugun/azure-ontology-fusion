# Review a recurring GL assessment pattern

A reviewer can retain a reference showing how the each-occurrence USD minimum was assessed on distinct observations in one submission. The artifact records the original rule authority, receipt hashes, counts of each outcome and the steward’s disposition. Using it as a reference requires a current grant on the submission.

1. Collect two through eight `decision_sha256` values from previously approved GL assessment decisions in the same submission. Use all catalog-backed decisions or all caller-supplied what-if decisions. Keep the edition digest for each catalog decision. For the single-submission exercise, make one decision on the original occurrence limit and one after approval of the separately cited endorsement. [Create and replay decisions](API_WORKFLOW.md)
2. With both `Knowledge.Read` and `Fact.Approver`, send the following body to `POST /knowledge/{kb}/submissions/{id}/patterns/gl-minimum-limit/preview`. Each receipt must still reproduce its original assessment. Inspect `summary.authority`, outcome counts and `supporting_decisions`, then retain the returned `candidate_sha256`. The preview reads the archive and canonical facts.

   ```json
   {"decision_sha256s":["<first-decision-sha256>","<second-decision-sha256>"]}
   ```
3. A caller with those two roles and `Ontology.Steward` can post the same decision hashes plus `"disposition":"accept"` or `"disposition":"reject"` and a `rationale` to `.../patterns/gl-minimum-limit/{candidate_sha256}/review`. State why the repeated method should be retained or rejected. Keep source excerpts out of the rationale. Reversing the order of the hashes reproduces the same candidate. The first disposition, reviewer and server timestamp are immutable.
4. With the two read-and-approval roles, retrieve `GET .../patterns/gl-minimum-limit/{candidate_sha256}/review`. Check the returned `review_sha256` against the receipt retained at review. The archive records an explicit acceptance or rejection of a historical method. Publishing a guideline, committing a fact or issuing an underwriting action requires its own authorization and workflow.

Providing the same decision hash twice returns HTTP 422. Separate receipts that reuse a limit evidence anchor return HTTP 409, even if the reviewer, time coordinates, threshold or result digest changed. Each anchor identifies a source kind, content digest and locator. Separate passages in the same file can qualify as distinct observations. The report makes no claim that they have independent authors or corroborating documents. Source quotes, submitted amounts and prior decision rationales stay in the underlying decisions. [Implementation](../src/ontology_fusion/reasoning_patterns.py) · [HTTP tests](../tests/test_reasoning_patterns.py)
