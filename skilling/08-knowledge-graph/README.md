# 08 — Build a graph from approved facts

## Mechanism

The ontology is the vocabulary. The knowledge graph is the instantiated data. For a sample policy and coverage, an object-property edge can connect their IRIs; datatype predicates attach policy numbers or decimal amounts. An assertion resource can link the triple to evidence, a canonical version, an ontology release, and time intervals.

Do not infer entity identity from a display name. Two organizations can share a name; the same organization can change its name. Use governed entity keys and scope. An unknown relationship endpoint should not create an unrelated entity simply to make a graph look complete.

Graph generation starts from facts selected at explicit valid and knowledge times. Exporting all versions as identical unqualified triples would lose the distinction between an obsolete belief and a current answer. Include versioned assertions or label the snapshot coordinates unambiguously.

## Why a derived graph; the alternative

Keeping SQL authoritative gives corrections, review, and idempotent commits a clear transactional home. The graph can be rebuilt from those facts. A graph database could instead be the primary store, but then its transaction, temporal, identity, and governance behavior must satisfy the same requirements. Choosing a graph product does not solve those requirements automatically.

RDF export is useful for interchange and local semantic validation. Fabric's materialized ontology graph is a separate service feature and may use a different execution representation. Publishing Turtle alone is not proof that a Fabric graph exists or that its refresh is complete.

## Read the code

Read `src/ontology_fusion/graph.py` and its tests. Locate IRI construction, literal datatypes, relationship projection, provenance, time filters, and deterministic ordering. Check how an empty graph differs from a failed projection. See [the architecture](../../docs/ARCHITECTURE.md) for the storage authority boundary.

## Fifteen-minute exercise

Open the graph generated from the one submission. Locate the policy, coverage, and limit value. Trace the assertion's provenance to the Markdown. Produce before/after correction snapshots and identify which business triple changed and which historical assertion remains. Parse the export again to confirm valid RDF syntax.

## Primary references

- [RDF concepts](https://www.w3.org/TR/rdf11-concepts/)
- [PROV ontology](https://www.w3.org/TR/prov-o/)
- [SPARQL query language](https://www.w3.org/TR/sparql11-query/)
- [Fabric graph materialization](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-graph)
