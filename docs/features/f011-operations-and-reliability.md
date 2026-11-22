# F011 — Operations and reliability

Trace a reviewed write from the HTTP response to a durable graph projection. The API handles the request, and a separately configured dispatcher and worker deliver projection events.

1. Read `GET /healthz` to check the serving mode and version. Use an authorized reader for `GET /context` and verify the expected ontology digest. Health alone checks process availability.
2. In an acceptance submission, approve the candidate through [fact review](f006-canonical-bitemporal-facts.md). The batch commit records its outbox event. Use the existing queue and authenticated operator commands `dispatch` and `worker-once` to deliver it. Select the PostgreSQL projection target when building persistent graph generations.
3. Inspect the dispatch count and worker settlement result. The worker completes the message after durable work, abandons retryable failures and can dead-letter invalid or exhausted events. Use the scoped graph read to verify the projected result. Record run, version and generation identifiers in acceptance evidence. [Operations guide](../graph/OPERATIONS.md)

**Validation.** Exercise duplicate delivery and lock loss in the worker tests. Live acceptance checks the actual subscription’s queue, role grants, lock renewal and telemetry destination. [Worker tests](../../tests/test_worker.py) · [Telemetry tests](../../tests/test_telemetry.py) · [Live acceptance](../LIVE_ACCEPTANCE.md)
