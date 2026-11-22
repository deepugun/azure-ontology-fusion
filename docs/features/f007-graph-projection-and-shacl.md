# F007 — Graph projection and SHACL

Validate extracted claims against the serving bundle's SHACL shapes, then derive a time-specific RDF view after fact approval.

1. Inspect `status` and `errors` on the staged document candidate. SHACL validation checks the extracted graph against the profile. Inspect the shapes returned by `POST /ontology/{kb}/validate` when changing that profile.
2. As an authorized reader, call `GET /knowledge/{kb}/submissions/{id}/graph` with `valid_at` and `known_at`. Expect Turtle and inspect its subject, predicate and object for one approved fact. Change one timestamp to see the effect of a correction.
3. To persist an export, send the same timestamps as JSON to the sibling `POST …/graph/export` route. Inspect `snapshot_key`, `history_key`, `snapshot_triples` and `fact_versions`. The snapshot is time-filtered and the history includes superseded assertions. Persistent PostgreSQL traversal has a separate freshness check. [Graph traversal](f013-postgresql-graph-projection.md)

**Validation.** Compare the Turtle with canonical facts at the same clocks. RDF tests cover provenance and snapshot boundaries. Check archive reads and writes separately using the deployed storage identity. [Graph tests](../../tests/test_graph.py) · [HTTP operation tests](../../tests/test_operational_api.py)
