# Real PostgreSQL, one synthetic submission

These files were produced by scripts/demo_postgres_graph.py using the actual approval pipeline and canonical PostgreSQL backend. Document extraction and the Fabric row are deterministic representations of the existing submission. No Azure service was called.

- report.json records the exact server version and observed outcomes.
- snapshots.json contains the three bitemporal assertion snapshots.
- neighborhood.json contains three business entities and two relationships, with supporting canonical version IDs.
- history.nq is an RDF dataset with separate historical assertion graphs. Never use its unfiltered union as current truth.

The temporary application schema was removed after the rehearsal. The retained files are synthetic teaching and verification artifacts. They are not a representative accuracy benchmark.
