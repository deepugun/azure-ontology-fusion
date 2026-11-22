# Comparison with Nebula Insurance Brain

Reference snapshot: [gajakannan/nebula-insurance-brain at d7e6c667](https://github.com/gajakannan/nebula-insurance-brain/tree/d7e6c667429387532b8abbc334385ff84a20aea0). This is a standalone implementation inspired by architectural ideas; it is not a claim to reproduce Nebula's complete runtime or modify the upstream repository.

## What carries across

| Concern | Nebula reference | This repository |
| --- | --- | --- |
| Evidence | Source artifacts support assertions | Raw/analyzed/Markdown artifacts support validated field observations |
| Review | Review and canonical commit are separate concerns | Candidate digest review precedes canonical commit |
| Stable fact identity | FactSlot separates the question from changing answers | Scoped subject/predicate/qualifier slots identify facts |
| Time | Canonical versions represent valid and recorded history | Explicit bitemporal versions with interval splitting |
| Reliability | Commit/outbox patterns separate authority from projections | Transactional outbox and rebuildable RDF projection |
| Graph | Graph projections are distinct from canonical authority | RDF graph derives from approved canonical versions |

## Important differences

The audited Nebula snapshot uses PostgreSQL as the canonical runtime store and Python predicate contracts. Resolving a FactSlot does not itself write RDF or create graph nodes and edges. The slot is a normalized relational identity; a canonical answer version is stored separately. The hand-authored ontology interchange examples teach RDF/OWL but are not proof of an automatic ontology-to-runtime compiler.

This project makes the ontology release and extraction profile explicit inputs to the ingestion path. It adds the two proposed discovery sources: corpus-derived proposals and exported Fabric TTL, with separate reviewed source bindings. It uses Content Understanding, Azure OpenAI, Azure storage/SQL, and Microsoft IQ adapters. Its supplied profile is smaller than a general insurance knowledge platform: one policy/coverage per submission, explicit fields, and controlled relationships.

Nebula has its own broader domain, authorization, review, extraction, and runtime design. This project does not import all of those guarantees merely by using similar nouns. Its actual guarantees are demonstrated by its own code/tests and limited by the capability matrix.

## Where the ontology is in each design

In Nebula's runtime FactSlot stage, the predicate registry supplies the allowed predicate contract. SQL persists subject identity, predicate key/release, qualifiers, and relationship target where applicable. RDF interchange examples are a different layer.

Here, `ontology/baseline/ontology.ttl` contains the business definitions, and `profile.json` maps them into the executable extraction contract. The `ontology.py` compiler validates the supported profile and builds schema/shapes. Extracted fields become reviewed fact inputs, then canonical versions, then a graph projection. The graph is therefore populated from approved instances using ontology predicates, rather than treating each extracted string as a new schema term.

## Reference code to read

- [Nebula FactSlot resolver](https://github.com/gajakannan/nebula-insurance-brain/blob/d7e6c667429387532b8abbc334385ff84a20aea0/engine/packages/brain-factslots/src/brain_factslots/resolution.py)
- [Predicate registry](https://github.com/gajakannan/nebula-insurance-brain/blob/d7e6c667429387532b8abbc334385ff84a20aea0/engine/packages/brain-factslots/src/brain_factslots/predicates.py)
- [FactSlot persistence](https://github.com/gajakannan/nebula-insurance-brain/blob/d7e6c667429387532b8abbc334385ff84a20aea0/engine/packages/brain-persistence/src/brain_persistence/fact_slot_models.py)
- [Canonical temporal commit](https://github.com/gajakannan/nebula-insurance-brain/blob/d7e6c667429387532b8abbc334385ff84a20aea0/engine/packages/brain-temporal/src/brain_temporal/commit.py)
- [Ontology interchange examples](https://github.com/gajakannan/nebula-insurance-brain/tree/d7e6c667429387532b8abbc334385ff84a20aea0/planning-mds/examples/ontology-interchange)

Read implementation and planning documents with different expectations. A feature in a blueprint or registry may describe intended future behavior. The comparison above is pinned to the audited snapshot; recheck current upstream code before carrying these statements forward.
