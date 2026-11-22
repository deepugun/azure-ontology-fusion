# 00 — Follow one submission from bytes to answer

## What you are learning

Read [the architecture](../../docs/ARCHITECTURE.md) beside the local demo output. The same synthetic insurance submission is used throughout the tests. Fixtures representing parser output, Fabric rows, model output, or a correction are views or events for that submission, not additional sample submissions.

The document says who is insured, which coverage applies, and what a limit is. The ontology says what `Policy`, `Coverage`, and the allowed properties mean. The extractor proposes values. Review determines which claims become canonical. SQL stores their history. The graph exposes approved relationships. Chat retrieval assembles evidence and gives an answer with its sources and time context.

## Why this decomposition

A single “PDF to graph” call is attractive because it has fewer components. It is harder to audit: a missing graph edge could be an OCR error, extraction error, wrong ontology mapping, rejected claim, or projection failure. Persisted stage artifacts let you distinguish those cases and replay only the necessary step.

The price is extra storage, versioning, and coordination. Keep that cost controlled by hashing artifacts, using bounded retention policies, and avoiding needless copies. An artifact hash identifies bytes; it does not by itself prove that those bytes are trustworthy.

## Read the code

Start at the HTTP facts route in `src/ontology_fusion/operational_api.py`. Follow its scope and time parameters into `temporal.py`, then find how `pipeline.py` uses a reviewed candidate to commit those facts. Use the test files as small executable examples. `src/ontology_fusion/integrations/` holds external-service boundaries; they should not hide business approval rules.

## Fifteen-minute exercise

1. Start the synthetic serving API as shown in the [walkthrough](../../docs/WALKTHROUGH.md). Open its API explorer and read `GET /ontology/insurance`.
2. Query the facts route for August 1, 2026, as known on November 10. Find the each-occurrence limit and its supporting quote.
3. Keep the business date fixed and move knowledge time to November 20. The reviewed limit changes from USD 2 million to USD 3 million. Find the endorsement in the source.
4. Submit the same date pair to `POST /chat`. Match the cited predicate and value to the approved fact. Describe the effect of changing the business date to March.
5. Compare your observation with the [API evaluation](../../docs/evals/API_EVALUATION.md). Record which dates, source evidence and release you used.

## Check your understanding

Changing a limit from two million to three million normally creates a **new fact version**, not a new ontology class. Introducing a previously unsupported kind of deductible may require an ontology/profile proposal. A human must determine which case applies.

## Read next

Go to [ontology standards](../02-ontology/README.md). The primary semantic references are [RDF concepts](https://www.w3.org/TR/rdf11-concepts/) and [Turtle](https://www.w3.org/TR/turtle/). The project's decisions are in [DECISIONS.md](../../docs/DECISIONS.md).
