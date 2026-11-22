"""Local forward chaining over six RDFS rules for ordinary RDF graphs."""
from dataclasses import dataclass

from rdflib import BNode, Graph, RDF, RDFS, URIRef
from rdflib.term import Identifier

RULE_TABLE = "fusion-rdfs/1"
MAX_TRIPLES = 10_000
MAX_MATCHES = 500_000
Resource = (URIRef, BNode)
Triple = tuple[Identifier, Identifier, Identifier]


@dataclass(frozen=True)
class Step:
    rule: str
    left: int
    right: int
    conclusion: Triple


def terms(triple: Triple) -> tuple[str, str, str]:
    """Render one triple for deterministic sorting and JSON witness records."""
    s, p, o = triple
    return s.n3(), p.n3(), o.n3()


def _matches(fact: Triple, graph: Graph):
    s, p, o = fact
    # Join this fact with existing schema as the data-side premise.
    for top in graph.objects(p, RDFS.subPropertyOf):
        if isinstance(top, URIRef):
            yield "property-value", fact, (p, RDFS.subPropertyOf, top), (s, top, o)
    for cls in graph.objects(p, RDFS.domain):
        if isinstance(cls, Resource):
            yield "domain", fact, (p, RDFS.domain, cls), (s, RDF.type, cls)
    if isinstance(o, Resource):
        for cls in graph.objects(p, RDFS.range):
            if isinstance(cls, Resource):
                yield "range", fact, (p, RDFS.range, cls), (o, RDF.type, cls)
        if p == RDF.type:
            for cls in graph.objects(o, RDFS.subClassOf):
                if isinstance(cls, Resource):
                    yield "type", fact, (o, RDFS.subClassOf, cls), (s, RDF.type, cls)

    # A newly learned schema fact must also match previously seen data.
    if not isinstance(o, Resource):
        return
    if p in (RDFS.subClassOf, RDFS.subPropertyOf):
        rule = "subclass" if p == RDFS.subClassOf else "subproperty"
        for low in graph.subjects(p, s):
            yield rule, (low, p, s), fact, (low, p, o)
        for top in graph.objects(o, p):
            if isinstance(top, Resource):
                yield rule, fact, (o, p, top), (s, p, top)
    if p == RDFS.subClassOf:
        for item in graph.subjects(RDF.type, s):
            yield "type", (item, RDF.type, s), fact, (item, RDF.type, o)
    elif p == RDFS.subPropertyOf and isinstance(s, URIRef) and isinstance(o, URIRef):
        for item, value in graph.subject_objects(s):
            yield "property-value", (item, s, value), fact, (item, o, value)
    elif p == RDFS.domain and isinstance(s, URIRef):
        for item, value in graph.subject_objects(s):
            yield "domain", (item, s, value), fact, (item, RDF.type, o)
    elif p == RDFS.range and isinstance(s, URIRef):
        for item, value in graph.subject_objects(s):
            if isinstance(value, Resource):
                yield "range", (item, s, value), fact, (value, RDF.type, o)


def derive(assertions: Graph) -> tuple[Graph, list[Triple], list[Step]]:
    """Return closure and one ordered, two-premise witness per new triple."""
    if len(assertions) > MAX_TRIPLES:
        raise ValueError("RDFS input exceeds the triple budget")
    inputs = sorted(assertions, key=terms)
    ordered = list(inputs)
    indexes = {triple: i for i, triple in enumerate(inputs)}
    known = Graph()
    for triple in inputs:
        known.add(triple)
    proof = []
    matches = 0
    # list iteration sees appended conclusions, so every new triple eventually
    # takes its turn on both sides of the rule joins.
    for fact in ordered:
        pending = []
        for rule, left, right, conclusion in _matches(fact, known):
            matches += 1
            if matches > MAX_MATCHES:
                raise ValueError("RDFS inference exceeds the rule-match budget")
            if conclusion not in indexes:
                pending.append((rule, indexes[left], indexes[right], conclusion))
        # Stable premise numbers make byte-for-byte witnesses reproducible even
        # when RDFLib enumeration order changes across processes.
        for rule, left_i, right_i, conclusion in sorted(pending, key=lambda row: row[:3]):
            if conclusion in indexes:
                continue
            if len(ordered) >= MAX_TRIPLES:
                raise ValueError("RDFS closure exceeds the triple budget")
            indexes[conclusion] = len(ordered)
            ordered.append(conclusion)
            known.add(conclusion)
            proof.append(Step(rule, left_i, right_i, conclusion))
    return known, inputs, proof


def closure(graph: Graph) -> Graph:
    """Keep the caller's RDF terms, including the identity of its blank nodes."""
    return derive(graph)[0]
