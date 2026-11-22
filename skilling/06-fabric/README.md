# 06 — Fabric ontology, bindings, and MCP

## Mechanism

Fabric adds a structured-data discovery path and a governed retrieval surface. Its Ontology Agent can help propose entities, properties, relationships, and source bindings. A steward reviews the result. TTL export becomes an input to our comparison/release process; data bindings remain separate mapping information that must also be retained.

Use three distinct surfaces correctly:

| Surface | Use here |
| --- | --- |
| Metadata/TTL snapshot | Reproducible ontology proposal and semantic diff |
| Ontology MCP endpoint | Questions grounded in a particular ontology item |
| Fabric IQ MCP endpoint | Power BI report/semantic-model discovery and read-only DAX |

The GA Fabric IQ MCP service does not currently expose ontologies or data agents. The ontology MCP service is a separate preview endpoint. Both require delegated user context in the documented current paths; do not assume a background managed identity can replace the user. Fabric IQ tool-contract versioning uses `X-Variants`, separately from the endpoint's `/v1/` path.

## Why this design; the alternative

Fabric source metadata reflects the organization's existing definitions and measures. Corpus discovery sees concepts expressed in documents. Combining them gives useful disagreements to resolve. An alternative is to designate one semantic model as the only master and force documents into it. That is simpler when the business vocabulary is stable, but can conceal concepts missing from the structured model.

Keep the platform-neutral ontology release in Git and produce a supported Fabric projection. This adds explicit mapping work but avoids treating subset interchange as lossless. A Fabric-native master is reasonable if the whole estate stays in Fabric and its semantic capabilities match the requirements.

## Read the code

Read the Fabric TTL import path, separate source bindings, reconciliation rules, IQ adapter, and [FABRIC_HANDOFF.md](../../docs/FABRIC_HANDOFF.md). Check that table/column bindings and original IRIs are preserved. Compare raw imported constructs with the supported extraction profile.

## Fifteen-minute exercise

Find `Policy` in the sample document proposals and Fabric metadata. Decide whether their definitions are actually compatible. Identify the binding for the policy key and limit value. Then explain how an import can succeed yet lose an OWL restriction. Do not test by overwriting an existing production ontology item.

## Primary references

- [Ontology Agent](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-agent)
- [TTL import/export](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-import-export)
- [Data bindings](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-bind-data)
- [Ontology MCP](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-mcp-server)
- [Fabric IQ MCP and versioning](https://learn.microsoft.com/en-us/fabric/iq/connectors/fabric-iq-mcp)
