# 17 — Fabric notebooks, Spark, and Delta tables

## Mechanism

OneLake files become analytical tables through an explicit transformation. `notebooks/promote_to_delta.py` splits that work into a pure Python `build_tables` function and a Spark `promote_to_delta` function. The first validates source/candidate/Markdown hashes and generates deterministic rows. The second uses the existing Fabric notebook session and attached Lakehouse.

Six tables retain artifacts, extracted fields, graph manifests, nodes, edges, and literals. Every row includes tenant, knowledge-base, and submission scope. Graph rows also carry a `projection_id` and named-graph context. Delta MERGE inserts rows by stable keys and only advances the allowed review-status field. It does not overwrite old graph projections.

The graph tables are a useful interchange projection, not automatically a Fabric native Graph item. They include assertion/provenance information as well as business triples. Build reviewed business views and bindings before presenting them as a policy/coverage graph to an analyst.

## Why Spark and Delta; the alternative

Spark runs naturally inside an existing Fabric Lakehouse and Delta supports transactional table updates. The pure transformation can be inspected without a Spark cluster, which keeps local tests fast. A Fabric Data Factory pipeline or table-load API can be simpler for uncomplicated file ingestion. Whichever route is chosen must preserve keys, review status, provenance, and time fields.

Avoid writing ad hoc Parquet files under `Tables` and assuming they form a valid managed Delta table. A transaction log and catalog registration matter. Select one graph projection and apply both valid/recorded-time filters to assertion metadata: a single history projection still contains superseded beliefs. A raw union of its triples is not a current business view.

## Fifteen-minute exercise

Run `python notebooks/promote_to_delta.py --help`. Supply the one sample's staged run directory and graph N-Quads artifact with `--output` to generate inspectable JSON. Verify the six table names, eight extracted field rows, stable IDs, and scope. Run twice and compare the row identities.

In an existing Fabric notebook, import the module and call `promote_to_delta(spark, build_tables(...))`. The repository does not create a Spark environment or Lakehouse. Validate the MERGE and table-read behavior in your tenant; a pure Python test does not establish Spark execution.

## Primary references

- [Fabric Lakehouse overview](https://learn.microsoft.com/en-us/fabric/data-engineering/lakehouse-overview)
- [Delta concurrency control](https://learn.microsoft.com/en-us/fabric/data-engineering/delta-lake-concurrency-control)
- [Lakehouse API](https://learn.microsoft.com/en-us/fabric/data-engineering/lakehouse-api)
- [Delta Lake merge](https://docs.delta.io/latest/delta-update.html)
