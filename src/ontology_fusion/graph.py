"""RDF knowledge graph projections of approved bitemporal fact versions.

Canonical truth remains in the scoped fact store. A Dataset preserves every
assertion in its own named graph; a snapshot graph answers a particular pair of
business/knowledge times. Querying the union of all historical graphs would
mix old and new assertions, so ``default_union`` is intentionally false.
"""

from __future__ import annotations

from dataclasses import asdict, replace
from datetime import datetime
from hashlib import sha256
from typing import Iterable

from rdflib import Dataset, Graph, Literal, Namespace, RDF, URIRef, XSD

from .temporal import FactVersion, Scope, canonical_json, iso, utc


PROV = Namespace("http://www.w3.org/ns/prov#")
FUSION = Namespace("https://w3id.org/ontology-fusion/meta#")


def _root(scope: Scope) -> str:
    return "urn:ontology-fusion:scope:" + scope.key


def _object(version: FactVersion):
    if version.slot.object_entity:
        return URIRef(version.slot.object_entity)
    value = version.value
    if isinstance(value, dict) and set(value) <= {"value", "datatype"} and "value" in value:
        datatype = value.get("datatype")
        if datatype is not None and not str(datatype).startswith(str(XSD)):
            raise ValueError("Typed scalar values must use an XML Schema datatype")
        return Literal(value["value"], datatype=URIRef(datatype) if datatype else None)
    if isinstance(value, (dict, list)) or value is None:
        # Preserve arbitrary structured values without inventing ontology edges.
        return Literal(canonical_json(value), datatype=RDF.JSON)
    return Literal(value)


def _add_version(graph: Graph, scope: Scope, version: FactVersion) -> None:
    if version.scope != scope:
        raise ValueError("A graph projection must not mix tenant, knowledge base, or submission scopes")
    root = _root(scope)
    assertion = URIRef(root + ":assertion:" + version.version_id)
    slot = URIRef(root + ":slot:" + version.slot.key)
    subject, predicate, obj = URIRef(version.slot.subject), URIRef(version.slot.predicate), _object(version)
    graph.add((subject, predicate, obj))
    graph.add((assertion, RDF.type, RDF.Statement))
    graph.add((assertion, RDF.type, FUSION.FactVersion))
    graph.add((assertion, RDF.subject, subject))
    graph.add((assertion, RDF.predicate, predicate))
    graph.add((assertion, RDF.object, obj))
    graph.add((assertion, FUSION.factSlot, slot))
    graph.add((slot, RDF.type, FUSION.FactSlot))
    graph.add((slot, FUSION.qualifiers, Literal(canonical_json(dict(version.slot.qualifiers)), datatype=RDF.JSON)))
    graph.add((assertion, FUSION.ontologyVersion, Literal(version.ontology_version)))
    graph.add((assertion, FUSION.revision, Literal(version.revision, datatype=XSD.integer)))
    for predicate_name, value in (("validFrom", version.valid_from), ("validTo", version.valid_to),
                                  ("recordedFrom", version.recorded_from), ("recordedTo", version.recorded_to)):
        if value is not None:
            graph.add((assertion, FUSION[predicate_name], Literal(iso(value), datatype=XSD.dateTime)))
    if version.derived_from:
        graph.add((assertion, PROV.wasDerivedFrom, URIRef(root + ":assertion:" + version.derived_from)))
    for evidence in version.evidence:
        eid = sha256(canonical_json(asdict(evidence)).encode()).hexdigest()
        evidence_node = URIRef(root + ":evidence:" + eid)
        graph.add((assertion, PROV.wasDerivedFrom, evidence_node))
        graph.add((evidence_node, RDF.type, PROV.Entity))
        graph.add((evidence_node, FUSION.sourceId, Literal(evidence.source_id)))
        graph.add((evidence_node, FUSION.sourceKind, Literal(evidence.source_kind)))
        graph.add((evidence_node, FUSION.locator, Literal(evidence.locator)))
        graph.add((evidence_node, FUSION.quote, Literal(evidence.quote)))
        graph.add((evidence_node, FUSION.sha256, Literal(evidence.sha256)))


def build_dataset(scope: Scope, versions: Iterable[FactVersion], ontology: Graph | None = None) -> Dataset:
    """Build a repeatable history projection; write with ``format='trig'``.

    Rebuilding from the authoritative scoped history is an idempotent outbox
    consumer strategy. Save to a new Blob version/ETag-checked object before
    acknowledging messages. Do not append old copies of a closed assertion.
    """
    dataset = Dataset(default_union=False)
    dataset.bind("fusion", FUSION)
    dataset.bind("prov", PROV)
    root = _root(scope)
    if ontology is not None:
        ontology_graph = dataset.graph(URIRef(root + ":ontology"))
        for triple in ontology:
            ontology_graph.add(triple)
    for version in versions:
        graph = dataset.graph(URIRef(root + ":version:" + version.version_id))
        _add_version(graph, scope, version)
    return dataset


def snapshot_graph(scope: Scope, versions: Iterable[FactVersion], *, valid_at: datetime | str,
                   known_at: datetime | str, ontology: Graph | None = None, include_future_closures: bool = True) -> Graph:
    valid, known = utc(valid_at), utc(known_at)
    graph = Graph(identifier=URIRef(_root(scope) + ":snapshot"))
    graph.bind("fusion", FUSION)
    graph.bind("prov", PROV)
    if ontology is not None:
        for triple in ontology:
            graph.add(triple)
    seen_slots: set[str] = set()
    for version in versions:
        if version.scope != scope:
            raise ValueError("A graph projection must not mix scopes")
        if version.valid_from <= valid and (version.valid_to is None or valid < version.valid_to) and version.recorded_from <= known and (version.recorded_to is None or known < version.recorded_to):
            if version.slot.key in seen_slots:
                raise ValueError("Overlapping canonical versions for one slot at requested times")
            seen_slots.add(version.slot.key)
            _add_version(graph, scope, version if include_future_closures else replace(version, recorded_to=None))
    return graph
