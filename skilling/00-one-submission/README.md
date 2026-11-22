# 00 — Follow one submission from bytes to answer

## What you are learning

Read [the architecture](../../docs/ARCHITECTURE.md) beside the local demo output. The same synthetic insurance submission is used throughout the tests. Fixtures representing parser output, Fabric rows, model output, or a correction are views or events for that submission, not additional sample submissions.

The document says who is insured, which coverage applies, and what a limit is. The ontology says what `Policy`, `Coverage`, and the allowed properties mean. The extractor proposes values. Review determines which claims become canonical. SQL stores their history. The graph exposes approved relationships. Chat retrieval assembles evidence and gives an answer with its sources and time context.

## Why this decomposition

A single “PDF to graph” call is attractive because it has fewer components. It is harder to audit: a missing graph edge could be an OCR error, extraction error, wrong ontology mapping, rejected claim, or projection failure. Persisted stage artifacts let you distinguish those cases and replay only the necessary step.

The price is extra storage, versioning, and coordination. Keep that cost controlled by hashing artifacts, using bounded retention policies, and avoiding needless copies. An artifact hash identifies bytes; it does not by itself prove that those bytes are trustworthy.

## Read the code

Start in `src/ontology_fusion/cli.py`, follow the pipeline entry point, then inspect extraction, governance, temporal storage, graph, and chat modules. Use the test files as small executable examples. `src/ontology_fusion/integrations/` holds external-service boundaries; they should not hide business approval rules.

## Fifteen-minute exercise

1. Run the local demo from the root README.
2. Find the raw submission, normalized Markdown, extracted fields, ontology release, graph output, and chatbot result.
3. Choose the each-occurrence limit. Trace it back to its evidence and forward to its slot/version.
4. Identify which outputs are synthetic fixture responses and which were computed by real application code.
5. Explain what you would rerun if the OCR text were wrong, then explain what you would rerun if only the graph export failed.

## Check your understanding

Changing a limit from two million to three million normally creates a **new fact version**, not a new ontology class. Introducing a previously unsupported kind of deductible may require an ontology/profile proposal. A human must determine which case applies.

## Read next

Go to [ontology standards](../02-ontology/README.md). The primary semantic references are [RDF concepts](https://www.w3.org/TR/rdf11-concepts/) and [Turtle](https://www.w3.org/TR/turtle/). The project's decisions are in [DECISIONS.md](../../docs/DECISIONS.md).
