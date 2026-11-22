# F008 — Fabric Delta loading

Turn one staged extraction run into scoped Lakehouse datasets. REST supplies the staged candidate and optional graph export. Delta promotion runs inside Fabric.

1. Stage the source through the [ingestion API](f004-content-understanding-ingestion.md). Locate the run’s candidate, source bytes, Markdown and fields in its authorized archive or OneLake replica. Include the commit receipt when promoting an approved run.
2. For graph datasets, call `POST /knowledge/{kb}/submissions/{id}/graph/export` with both timestamps and obtain the N-Quads history via its `history_key`. Use the same submission scope for all inputs.
3. Run the promotion notebook with the run directory and optional history. Inspect `artifact_manifest` and `extracted_fields`; history additionally populates `graph_manifest`, `graph_nodes`, `graph_edges` and `graph_literals`. Check source digests, review status and the selected graph projection.
4. In the attached Lakehouse, execute the Spark promotion to merge rows by their deterministic IDs. Query the resulting tables and check counts. Complete ontology bindings and any graph materialization in Fabric. [Notebook](../../notebooks/promote_to_delta.py) · [Fabric handoff](../FABRIC_HANDOFF.md)

**Validation.** The table transformation tests use the staged files and check scope and checksums. Live acceptance exercises Spark merge, workspace permissions, table visibility and repeat promotion. [Notebook tests](../../tests/test_fabric_notebook.py)
