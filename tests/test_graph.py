"""Graph tests use the same submission evidence as temporal tests."""

from dataclasses import replace
import unittest

from rdflib import Dataset, Graph, Literal, RDF, URIRef, XSD

from ontology_fusion.graph import build_dataset, snapshot_graph, FUSION, PROV
from ontology_fusion.temporal import FactSlot, SQLiteFactStore
from test_temporal import sample_fact, SCOPE, SLOT


class GraphTests(unittest.TestCase):
    def setUp(self):
        self.store = SQLiteFactStore()
        self.store.commit(SCOPE, sample_fact(1_900_000), recorded_at="2026-03-01T00:00:00Z", command_id="first", expected_revision=0)
        self.store.commit(SCOPE, sample_fact(2_000_000), recorded_at="2026-04-01T00:00:00Z", command_id="fix", expected_revision=1)

    def tearDown(self):
        self.store.close()

    def test_history_has_named_graphs_without_ambiguous_union(self):
        dataset = build_dataset(SCOPE, self.store.history(SCOPE))
        self.assertFalse(dataset.default_union)
        self.assertEqual(len(list(dataset.quads((URIRef(SLOT.subject), URIRef(SLOT.predicate), None, None)))), 2)
        encoded = dataset.serialize(format="trig")
        recovered = Dataset().parse(data=encoded, format="trig")
        self.assertEqual(len(recovered), len(dataset))
        self.assertEqual(set(dataset.quads()), set(build_dataset(SCOPE, self.store.history(SCOPE)).quads()))

    def test_snapshots_choose_correct_knowledge_time_and_include_evidence(self):
        before = snapshot_graph(SCOPE, self.store.history(SCOPE), valid_at="2026-02-01T00:00:00Z", known_at="2026-03-15T00:00:00Z")
        after = snapshot_graph(SCOPE, self.store.history(SCOPE), valid_at="2026-02-01T00:00:00Z", known_at="2026-04-01T00:00:00Z")
        self.assertIn((URIRef(SLOT.subject), URIRef(SLOT.predicate), Literal(1_900_000)), before)
        self.assertIn((URIRef(SLOT.subject), URIRef(SLOT.predicate), Literal(2_000_000)), after)
        self.assertNotIn((URIRef(SLOT.subject), URIRef(SLOT.predicate), Literal(1_900_000)), after)
        self.assertEqual(len(list(after.subjects(RDF.type, FUSION.FactVersion))), 1)
        self.assertTrue(list(after.triples((None, PROV.wasDerivedFrom, None))))
        self.assertTrue(list(after.triples((None, FUSION.sha256, None))))

    def test_relationship_is_edge_and_ontology_retained(self):
        relationship = replace(sample_fact(), slot=FactSlot(SLOT.subject, "urn:rel:hasCoverage", object_entity="urn:coverage:gl"), value=None)
        self.store.commit(SCOPE, relationship, recorded_at="2026-03-01T00:00:00Z", command_id="relationship", expected_revision=0)
        ontology = Graph()
        ontology.add((URIRef("urn:rel:hasCoverage"), RDF.type, URIRef("http://www.w3.org/2002/07/owl#ObjectProperty")))
        graph = snapshot_graph(SCOPE, self.store.history(SCOPE), valid_at="2026-01-01T00:00:00Z", known_at="2026-04-01T00:00:00Z", ontology=ontology)
        self.assertIn((URIRef(SLOT.subject), URIRef("urn:rel:hasCoverage"), URIRef("urn:coverage:gl")), graph)
        self.assertTrue(set(ontology).issubset(set(graph)))

    def test_cross_scope_projection_fails_closed(self):
        wrong = replace(SCOPE, tenant_id="another-tenant")
        with self.assertRaisesRegex(ValueError, "scope"):
            build_dataset(wrong, self.store.history(SCOPE))
        with self.assertRaisesRegex(ValueError, "scope"):
            snapshot_graph(wrong, self.store.history(SCOPE), valid_at="2026-01-01T00:00:00Z", known_at="2026-04-01T00:00:00Z")

    def test_duplicate_active_slot_fails_instead_of_showing_conflicting_answer(self):
        versions = self.store.history(SCOPE)
        active = [v for v in versions if v.recorded_to is None][0]
        with self.assertRaisesRegex(ValueError, "Overlapping"):
            snapshot_graph(SCOPE, [active, active], valid_at="2026-01-01T00:00:00Z", known_at="2026-04-01T00:00:00Z")

    def test_typed_decimal_scalar_projects_ontology_datatype(self):
        store = SQLiteFactStore()
        try:
            store.commit(SCOPE, sample_fact({"value": "2000000.00", "datatype": str(XSD.decimal)}), recorded_at="2026-03-01T00:00:00Z", command_id="decimal", expected_revision=0)
            graph = snapshot_graph(SCOPE, store.history(SCOPE), valid_at="2026-01-01T00:00:00Z", known_at="2026-04-01T00:00:00Z")
            literal = next(graph.objects(URIRef(SLOT.subject), URIRef(SLOT.predicate)))
            self.assertEqual(literal.datatype, XSD.decimal)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
