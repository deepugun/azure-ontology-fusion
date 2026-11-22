# 02 — RDF, Turtle, OWL, SHACL, and extraction schemas

## Mechanism

RDF represents statements as subject–predicate–object triples. Subjects and predicates use IRIs; objects are either IRIs or literals. Turtle is a readable serialization. OWL adds formal vocabulary for classes and properties. SHACL describes constraints to validate an RDF data graph. RDFLib parses and builds these graphs in Python.

Keep three schemas separate:

| Schema | Question it answers |
| --- | --- |
| OWL/RDFS ontology | What do the business concepts and properties mean? |
| SHACL shapes | Does this graph satisfy our data constraints? |
| Extraction JSON Schema | Can the model return this required JSON structure? |

For example, a coverage is an instance of a class. A predicate can connect it to a policy or to a typed monetary amount. `rdfs:domain` and `rdfs:range` contribute semantics and inference; they are not equivalent to a form validator's required-field rules. Missing knowledge is not automatically false under OWL's open-world interpretation.

The compiler in this project handles an explicitly supported profile of ontology and extraction metadata. It is not a general OWL-to-JSON-Schema theorem prover. If a construct cannot be represented, stop or surface a loss report. Do not silently pretend that a restriction, unit, or cardinality survived.

## Why these choices; the alternative

Turtle is reviewable in Git and portable between platforms. SHACL complements it with executable constraints. A proprietary ontology-only representation can integrate more deeply with one product but makes cross-platform interchange and semantic diffing harder. The project keeps a governed master release and creates platform projections.

An ontology can be small and still useful. Resist making every scalar into a class. A separate limit entity is useful when it has identity, multiple attributes, or relationships; a literal amount plus qualifiers can be simpler when it is only an answer value. The ontology steward makes that modeling decision.

## Read the code

Read `ontology/baseline/ontology.ttl`, `profile.json`, `fabric-bindings.json`, and `src/ontology_fusion/ontology.py`. Find original IRI preservation, domain/range checks, conflict handling, digest-bound review, and graph validation. Confirm that source namespaces are not reduced to local names during reconciliation. RDFLib handles RDF; pySHACL executes shapes; jsonschema validates discovered tool contracts.

## Fifteen-minute exercise

Locate one class, one object property, and one datatype property in the sample ontology. Trace the datatype property to its generated JSON field and its RDF literal. Then introduce an unsupported term in a copy and observe an explicit failure. Explain why matching labels are insufficient evidence of equivalence.

## Primary references

- [Turtle](https://www.w3.org/TR/turtle/)
- [OWL 2 primer](https://www.w3.org/TR/owl2-primer/)
- [SHACL](https://www.w3.org/TR/shacl/)
- [RDFLib documentation](https://rdflib.readthedocs.io/)
- [Fabric interchange mappings](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-import-export)
