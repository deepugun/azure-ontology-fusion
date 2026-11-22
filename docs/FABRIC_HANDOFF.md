# Fabric handoff: definitions, data, bindings, and graph

Fabric integration has four separate deliverables. Keep them separate in your acceptance record.

| Deliverable | Contents | What it does not imply |
| --- | --- | --- |
| Master ontology release | TTL, profile, shapes, digest, review evidence | A Fabric item already exists |
| Fabric interchange projection | Supported classes/properties/relationships and semantic-loss report | All OWL semantics are retained |
| Source data projection | Raw/extracted artifacts and curated tabular/graph data | A file is a managed Delta table |
| Fabric binding/configuration | Entity keys, table/column mappings, relationships, refresh | A graph is materialized and query-ready |

## 1. Reverse engineer the existing Fabric model

Use the Ontology Agent in its supported interactive experience to inspect approved Fabric sources and propose business entities and relationships. Review definitions and keys against the real data. A column called `CustomerId` does not establish that it identifies the insured, broker, account, or policyholder.

Export the ontology as TTL. Retain the ontology item/workspace identifiers, export time, source-model version where available, table/column bindings, entity keys, and an export digest. Feed that snapshot into reconciliation with the corpus proposals. The repository does not invent an unattended “run Ontology Agent” endpoint.

Reference: [Ontology Agent](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-agent).

## 2. Review and project the approved ontology

Preserve full source IRIs. Resolve definitions, domain/range, datatype, synonym, hierarchy, and unit conflicts. An exact-name match is a candidate alignment, not sufficient proof of semantic equivalence.

For a new Fabric projection, create an empty ontology item using your existing administrative process, then import the supported TTL. Do not overwrite a populated ontology as though the preview supported arbitrary in-place TTL merge. Download the import report before closing it and export the result again for comparison. Review transformed or omitted constructs explicitly.

Reference: [Import/export and supported mappings](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-import-export).

## 3. Load data into appropriate Fabric surfaces

The archive adapter can publish raw bytes, Markdown, fields, and graph artifacts into OneLake `Files`. Those artifacts are useful for audit and reprocessing. `notebooks/promote_to_delta.py` supplies the table transformation: its pure Python path validates the staged artifacts and emits inspectable records; its Spark path loads them into an existing attached Lakehouse. A pipeline or supported table-load operation is an alternative.

For the supplied profile, retain the policy identifier, entity IRIs, ontology release, source ID/hash, predicate IRI, typed value, qualifiers, and all valid/recorded columns. If a current-only table is produced for a consumer, label it explicitly and keep historical versions available separately. Never infer business-valid time from a file's last-modified time.

The supplied notebook emits six application tables: `artifact_manifest`, `extracted_fields`, `graph_manifest`, `graph_nodes`, `graph_edges`, and `graph_literals`, prefixed with `ontology_fusion` by default. These preserve source/review context and graph projection identity. Create reviewed business views from these tables before binding business entities. Select one `projection_id` **and** apply both valid-time and recorded-time predicates from the assertion metadata. One history projection still contains superseded versions; selecting its ID alone does not create a current view. The Python transformation is locally testable; the Spark/Delta execution requires live Fabric acceptance.

For the existing transactional source, `integrations/fabric_sql.py` reads the reviewed view `dbo.ontology_policy_coverage` with bounded, parameterized tenant/policy filters. It does not let an LLM emit SQL. See that module's `COLUMNS` constant for the exact source contract. The view's permissions remain an environment responsibility; application filters are not a substitute for source authorization.

References: [OneLake API access](https://learn.microsoft.com/en-us/fabric/onelake/onelake-access-api), [Lakehouse table load](https://learn.microsoft.com/en-us/fabric/data-engineering/lakehouse-api).

## 4. Bind the ontology to curated data

Bind entity keys and properties to the appropriate tables/columns. Define joins deliberately. Do not use a display name as a stable identity key. Validate one concrete policy and its coverage against the sample before enabling broad queries.

Binding adds semantic meaning without copying the underlying data into the ontology definition. It is not equivalent to importing source instance triples from TTL. Changes in source rows may require refreshing the ontology/graph experience according to the service's current behavior.

Reference: [Data binding](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-bind-data).

## 5. Materialize a graph only when needed

Fabric can optionally materialize an eligible subset of ontology entities and relationships. Check current source limitations and entity-key requirements. Wait for successful materialization/refresh before claiming that the graph is query-ready. A failed or stale graph must not be represented as an up-to-date current view.

The repository's RDF graph and a Fabric materialized graph are different projections of approved facts. Validate their entity counts, relationship meaning, selected time coordinates, and provenance rather than assuming their physical representations match.

Reference: [Materialize an ontology graph](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-graph).

## 6. Connect the chatbot to the correct endpoint

For ontology-specific retrieval, use the configured ontology MCP endpoint. For Power BI report/semantic-model retrieval, use Fabric IQ MCP. Discover tool schemas and constrain allowed read tools. The GA Fabric IQ MCP endpoint currently does not expose ontology or data-agent tools.

Current service-principal limitations mean a managed identity is not a substitute for delegated user access on these paths. Do not work around a permission failure by broadening identities invisibly. Display the source as unavailable and retain other valid evidence in a partial response.

References: [Ontology MCP](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server), [Fabric IQ MCP](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp).

## Acceptance questions

Can you point to the exact master release? Can you show the semantic differences after import? Are entity keys and source bindings correct? Is the table actually queryable? Is the graph refreshed? Does a restricted user see only permitted data? Does the chatbot identify whether its Fabric evidence is a current result or a recorded historical snapshot?
