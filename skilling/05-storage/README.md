# 05 — Blob Storage, ADLS, and OneLake artifacts

## Mechanism

Store original bytes before creating derived data. The useful chain is raw document → analyzer JSON → exact Markdown → candidate fields → approved release/facts → graph projection. Each link has a source/run identifier and a content digest. The raw document remains the basis for reprocessing when an extractor changes.

Blob Storage is the Azure object store. ADLS Gen2 adds hierarchical namespace behavior for data-lake workloads. OneLake exposes compatible storage access patterns for Fabric items. These related interfaces have different authorization and path rules; swapping hostnames blindly is not a complete integration.

Separate raw and derived paths. Use tenant/scope identifiers supplied by trusted application context, safe generated object keys, explicit content types, and immutable or collision-checked writes. Do not put a bearer token, SAS query string, or document body in a log. A repeated request should refer to existing identical content, not overwrite a different submission.

## Why object storage; the alternative

Object storage is economical for large immutable artifacts and supports independent reprocessing. Keeping PDFs as SQL rows can simplify transactional linkage but increases database size and backup/restore cost. Keep document references and digests in SQL while the bytes live in object storage.

Publishing JSON/TTL to OneLake `Files` makes artifacts accessible; it does not make them managed tables. Use the explicit load/transform step for Delta tables. A table's schema, entity key, source ID, and temporal columns must survive that transformation.

## Read the code

Inspect the Blob/OneLake adapters under `src/ontology_fusion/integrations/` and the artifact store used by the pipeline. Locate the behavior on duplicate keys, unsafe paths, oversized bodies, and partially completed uploads. Read [the Fabric handoff](../../docs/FABRIC_HANDOFF.md) before binding uploaded data.

## Fifteen-minute exercise

Hash the one sample and identify every derived artifact that references it. Re-run ingestion and confirm the same identity is retained. Change one byte in a temporary copy and verify that the code detects different content. Identify the difference between the OneLake landing file and a queryable managed table.

## Primary references

- [Upload a blob with Python](https://learn.microsoft.com/en-us/azure/storage/blobs/storage-blob-upload-python)
- [ADLS Gen2 introduction](https://learn.microsoft.com/en-us/azure/storage/blobs/data-lake-storage-introduction)
- [OneLake access APIs](https://learn.microsoft.com/en-us/fabric/onelake/onelake-access-api)
- [Load files into Lakehouse tables](https://learn.microsoft.com/en-us/fabric/data-engineering/lakehouse-api)
