# 09 — Service Bus, workers, and the transactional outbox

## Mechanism

Document analysis and graph publication can outlive a browser request. A queue separates accepting work from completing it. A worker receives a message, validates its scope and payload, performs durable steps, and completes the message after success. Failures may cause the same message to be delivered again.

Design for at-least-once processing. Give a job and each irreversible logical operation an idempotency key. A retry with identical input can return the existing result; reuse of a key with different input must fail. Broker duplicate detection is helpful but does not replace application idempotency.

The outbox solves a specific atomicity problem: SQL cannot reliably commit a fact and send a Service Bus message as two unrelated writes. Write the fact and outbox row in the same SQL transaction. A dispatcher publishes pending rows. A crash after publish but before acknowledgement can publish again, so consumers still deduplicate.

## Why Service Bus; the alternative

Service Bus fits reliable work queues, explicit completion, retries, and dead-letter handling. Event Grid is useful for event notification; Event Hubs is useful for high-throughput event streams. They are different tools, not interchangeable names for a queue. A direct synchronous call is simpler for tiny local demos but does not provide durable backlog or independent worker recovery.

The repository uses existing messaging resources. It does not provision namespaces, queues, or role assignments. Operational limits, retention, delivery count, and alerting must match the existing environment.

## Read the code

Inspect the Service Bus adapter, worker entry point, temporal outbox methods, and tests. Find the exact point at which a message completes. Verify that transient HTTP failure does not create another canonical fact. Check how malformed input differs from a retryable outage.

## Fifteen-minute exercise

Deliver the same one-submission job twice through the local test seam. Confirm a single logical commit. Simulate failure after a durable commit and before projection; replay the outbox. Explain why “exactly once” cannot be claimed merely because a queue supports duplicate detection.

## Primary references

- [Service Bus overview](https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-messaging-overview)
- [Dead-letter queues](https://learn.microsoft.com/en-us/azure/service-bus-messaging/service-bus-dead-letter-queues)
- [Messaging choices](https://learn.microsoft.com/en-us/azure/architecture/guide/technology-choices/messaging)
- [Transactional outbox reference pattern](https://learn.microsoft.com/en-us/azure/architecture/databases/guide/transactional-out-box-cosmos) — the example uses Cosmos DB; this project applies the atomic outbox principle to SQL.
