"""Compare two complete vocabularies using a bounded, application-owned inference table."""
from collections import defaultdict
from itertools import permutations, product
from math import factorial

from rdflib import BNode, OWL, RDF, RDFS, URIRef, XSD

from .contracts import digest
from .ontology import parse_ttl
from .rdfs_reasoning import RULE_TABLE, closure

TERM_CHANGES = ("added_classes", "removed_classes", "added_properties", "removed_properties",
                "added_individuals", "removed_individuals")
PLAN_RULE_TABLE = "fusion-change/1"
MAX_TRIPLES = 10_000
MAX_OWL_ROUNDS = 32
MAX_RULE_MATCHES = 500_000
MAX_EXAMPLES = 100
LOGICAL_NAMESPACES = tuple(str(ns) for ns in (RDF, RDFS, OWL, XSD))
PROPERTY_TYPES = {RDF.Property, OWL.AnnotationProperty, OWL.DatatypeProperty, OWL.ObjectProperty,
                  OWL.TransitiveProperty, OWL.SymmetricProperty, OWL.FunctionalProperty,
                  OWL.InverseFunctionalProperty}


def _terms(graph):
    classes = {s for kind in (OWL.Class, RDFS.Class) for s in graph.subjects(RDF.type, kind)}
    properties = {s for kind in PROPERTY_TYPES for s in graph.subjects(RDF.type, kind)}
    individuals = {s for s, kind in graph.subject_objects(RDF.type) if kind in classes or kind == OWL.NamedIndividual}
    return {key: {term for term in values if isinstance(term, URIRef)} for key, values in
            (("classes", classes), ("properties", properties), ("individuals", individuals))}


def _reason(graph):
    """Alternate RDFS closure and the five OWL rules until no triples are added."""
    work = 0

    def add(triple):
        nonlocal work
        work += 1
        if work > MAX_RULE_MATCHES:
            raise ValueError("Change plan exceeded the OWL rule match budget")
        additions.add(triple)
        if len(additions) > MAX_TRIPLES:
            raise ValueError("Change plan exceeded the closure triple budget")

    for _ in range(MAX_OWL_ROUNDS):
        graph = closure(graph)
        if len(graph) > MAX_TRIPLES:
            raise ValueError("Change plan exceeded the closure triple budget")
        additions = set()
        for predicate, relation in ((OWL.equivalentClass, RDFS.subClassOf),
                                    (OWL.equivalentProperty, RDFS.subPropertyOf)):
            for left, right in graph.subject_objects(predicate):
                if isinstance(left, URIRef) and isinstance(right, URIRef):
                    add((left, relation, right))
                    add((right, relation, left))
        for left, right in graph.subject_objects(OWL.inverseOf):
            if isinstance(left, URIRef) and isinstance(right, URIRef):
                for forward, reverse in ((left, right), (right, left)):
                    for subject, obj in graph.subject_objects(forward):
                        if isinstance(obj, (URIRef, BNode)):
                            add((obj, reverse, subject))
        for kind in (OWL.SymmetricProperty, OWL.TransitiveProperty):
            for prop in graph.subjects(RDF.type, kind):
                if not isinstance(prop, URIRef):
                    continue
                for first, middle in graph.subject_objects(prop):
                    if not isinstance(middle, (URIRef, BNode)):
                        continue
                    if kind == OWL.SymmetricProperty:
                        add((middle, prop, first))
                    else:
                        for last in graph.objects(middle, prop):
                            if isinstance(last, (URIRef, BNode)):
                                add((first, prop, last))
        additions.difference_update(graph)
        if not additions:
            return graph
        if len(graph) + len(additions) > MAX_TRIPLES:
            raise ValueError("Change plan exceeded the closure triple budget")
        for triple in additions:
            graph.add(triple)
    raise ValueError("Change plan exceeded the rule round budget")


def _ground(graph):
    return {t for t in graph if not any(isinstance(term, BNode) for term in t)}


def _same_blank_structure(old, new):
    """Prove a bijection of blank nodes within a bounded search, keeping named terms fixed."""
    if len(old) != len(new) or len(old) > 1_024:
        return False
    if not old:
        return True

    def partitions(triples):
        patterns = defaultdict(list)
        for row in triples:
            for node in {term for term in row if isinstance(term, BNode)}:
                patterns[node].append(tuple("self" if term == node else "blank" if isinstance(term, BNode)
                                            else term.n3() for term in row))
        groups = defaultdict(list)
        for node, adjacent in patterns.items():
            groups[tuple(sorted(adjacent))].append(node)
        return groups

    left, right = partitions(old), partitions(new)
    if left.keys() != right.keys() or any(len(left[k]) != len(right[k]) for k in left):
        return False
    keys = sorted(left)
    nodes = [node for k in keys for node in sorted(left[k])]
    targets = [sorted(right[k]) for k in keys]

    def matches(group_order):
        mapping = dict(zip(nodes, (node for group in group_order for node in group)))
        return all(tuple(mapping.get(term, term) for term in row) in new for row in old)

    attempts = 1
    for group in targets:
        if len(group) > 6:
            return False
        attempts *= factorial(len(group))
        if attempts > 256:
            return False
    return any(matches(order) for order in product(*(permutations(group) for group in targets)))


def _sample(triples):
    return sorted([term.n3() for term in row] for row in triples)[:MAX_EXAMPLES]


def _unassessed_owl(graph):
    """Identify OWL terms whose semantics the planning inference table does not evaluate."""
    covered = {OWL.Class, OWL.ObjectProperty, OWL.DatatypeProperty, OWL.NamedIndividual, OWL.AnnotationProperty,
               OWL.Ontology, OWL.equivalentClass, OWL.equivalentProperty, OWL.inverseOf,
               OWL.SymmetricProperty, OWL.TransitiveProperty}
    skipped = set()
    for subject, predicate, obj in graph:
        for term in (predicate, obj):
            if isinstance(term, URIRef) and str(term).startswith(str(OWL)) and term not in covered:
                skipped.add(str(term))
        if predicate in (OWL.equivalentClass, OWL.equivalentProperty, OWL.inverseOf) and not (
                isinstance(subject, URIRef) and isinstance(obj, URIRef)):
            skipped.add(f"{predicate} (anonymous expression)")
    return sorted(skipped)


def run_plan(base_ttl: str, candidate_ttl: str) -> dict:
    """Report structural changes and new ground consequences under the named rule table."""
    base, candidate = parse_ttl(base_ttl), parse_ttl(candidate_ttl)
    if max(len(base), len(candidate)) > MAX_TRIPLES:
        raise ValueError("Change plan exceeded the asserted triple budget")
    before, after = _terms(base), _terms(candidate)
    changes = {}
    removed_terms = set()
    for kind in before:
        lost = before[kind] - after[kind]
        changes["removed_" + kind] = sorted(map(str, lost))
        changes["added_" + kind] = sorted(map(str, after[kind] - before[kind]))
        removed_terms.update(lost)
    removed_declarations = PROPERTY_TYPES | {OWL.Class, RDFS.Class, OWL.NamedIndividual}
    affected = {t for t in base if removed_terms.intersection(t)}
    dependents = {t for t in affected if not (t[0] in removed_terms and t[1] == RDF.type and t[2] in removed_declarations)}
    old_ground, new_ground = _ground(base), _ground(candidate)
    added, deleted = new_ground - old_ground, old_ground - new_ground
    old_blank, new_blank = len(base) - len(old_ground), len(candidate) - len(new_ground)
    uncertain_blanks = bool(old_blank or new_blank) and base_ttl != candidate_ttl and not _same_blank_structure(
        set(base) - old_ground, set(candidate) - new_ground)

    old_signature = {term for triple in base for term in triple if isinstance(term, URIRef)}
    unsupported = sorted(set(_unassessed_owl(base)) | set(_unassessed_owl(candidate)))
    old_closure, new_closure = _ground(_reason(base)), _ground(_reason(candidate))
    new_consequences = new_closure - old_closure
    over_old = {triple for triple in new_consequences if all(
        not isinstance(term, URIRef) or term in old_signature or str(term).startswith(LOGICAL_NAMESPACES)
        for term in triple)}
    if deleted:
        verdict, conservative = "undecided_not_an_extension", None
    elif uncertain_blanks:
        verdict, conservative = "undecided_blank_node_comparison", None
    elif over_old:
        verdict, conservative = "not_conservative_under_rule_table", False
    elif unsupported:
        verdict, conservative = "undecided_unsupported_owl", None
    else:
        verdict, conservative = "conservative_under_rule_table", True

    risk = "low"
    if dependents:
        risk = "high"
    elif removed_terms or deleted or over_old or uncertain_blanks or unsupported:
        risk = "medium"
    metrics = {name: len(changes[name]) for name in TERM_CHANGES}
    metrics.update(risk_score=risk, triples_affected=len(affected), dependent_triples=len(dependents),
                   triples_inserted=None if uncertain_blanks else len(added),
                   triples_deleted=None if uncertain_blanks else len(deleted),
                   ground_triples_inserted=len(added), ground_triples_deleted=len(deleted),
                   baseline_blank_node_triples=old_blank, candidate_blank_node_triples=new_blank,
                   strategy="ground_comparison" if uncertain_blanks else "exact",
                   consequence_scope="ground triples over the baseline signature",
                   rule_table=PLAN_RULE_TABLE, conservativity_verdict=verdict,
                   conservative_under_rule_table=conservative, new_consequences=len(new_consequences),
                   new_consequences_over_old_signature=len(over_old))
    details = {**changes, "example_limit": MAX_EXAMPLES, "added_ground_examples": _sample(added),
               "removed_ground_examples": _sample(deleted), "new_over_old_signature_examples": _sample(over_old),
               "unassessed_owl": unsupported, "rdfs_rule_table": RULE_TABLE,
               "rdfs_rules": ["subclass", "subproperty", "type", "property-value", "domain", "range"],
               "owl_rules": ["named-equivalent-class", "named-equivalent-property",
                             "inverse-property-assertion", "symmetric-property-assertion",
                             "transitive-property-assertion"]}
    return {"engine": "ontology-fusion", "engine_version": "1", "baseline_sha256": digest(base_ttl.encode()),
            "candidate_sha256": digest(candidate_ttl.encode()), "metrics": metrics, "raw": details}
