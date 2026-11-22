"""One submission corpus: alternate views of the same synthetic submission, not extra submissions."""
import unittest
from pathlib import Path
from ontology_fusion.discovery import CorpusSource, DiscoveryConfig, discover_ontology_from_corpus
from ontology_fusion.ontology import parse_ttl

NS = 'https://example.org/insurance/'

class FakeModel:
    def __init__(self, mode='normal'):
        self.mode = mode
    def complete_json(self, messages, schema, name):
        source = messages[-1]['content']
        label = 'Coverage' if self.mode != 'conflict' or 'secondary' not in source else 'CoverageThing'
        quote = 'Coverage'
        i = source.index(quote)
        return {'concepts': [{'iri': NS + 'Coverage', 'kind': 'Class', 'label': label,
                              'definition': 'Insurance coverage concept', 'domain': None, 'range': None,
                              'quote': quote, 'start': i, 'end': i + len(quote)}]}

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        sample = Path(__file__).resolve().parents[1] / 'examples/submission/submission.md'
        self.sample = sample.read_text()
        self.config = DiscoveryConfig(namespace=NS)
    def test_one_submission_produces_grounded_proposal_without_mutating_release(self):
        result = discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)], self.config)
        self.assertEqual(len(result.extensions), 1)
        self.assertTrue(result.to_dict()['review_required'])
        self.assertFalse(result.to_dict()['approved_ontology_mutated'])
        self.assertEqual(len(parse_ttl(result.proposed_ttl)), 3)
        self.assertEqual(result.coverage['documents'], 1)
        self.assertEqual(result.proposals[0].evidence[0].source_id, 'submission-001')
    def test_existing_approved_concept_is_not_added_again(self):
        from ontology_fusion.ontology import proposals_to_ttl
        proposal = discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)], self.config).extensions[0]
        approved = proposals_to_ttl([proposal])
        result = discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)], self.config, approved_ttl=approved)
        self.assertEqual(len(result.extensions), 0)
        self.assertEqual(result.existing_matches, (NS+'Coverage',))
    def test_conflicting_definitions_fail_closed(self):
        docs = [CorpusSource('submission-001', self.sample), CorpusSource('secondary', 'secondary Coverage')]
        result = discover_ontology_from_corpus(FakeModel('conflict'), docs, self.config)
        self.assertEqual(len(result.conflicts), 1)
        self.assertEqual(result.proposed_ttl, '')
    def test_minimum_distinct_sources_and_budget(self):
        result = discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)],
                     DiscoveryConfig(namespace=NS, min_distinct_sources=2))
        self.assertEqual(len(result.extensions), 0)
        self.assertEqual(result.unsupported[0]['reason'], 'INSUFFICIENT_SOURCE_SUPPORT')
        with self.assertRaises(ValueError):
            discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)],
                DiscoveryConfig(namespace=NS, max_total_characters=5))
    def test_invalid_resource_budgets_rejected_before_model_call(self):
        for kwargs in ({'max_documents': 0}, {'max_total_characters': 0},
                       {'max_document_characters': 0}, {'max_candidates_per_document': 0}):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError, 'budgets must be positive'):
                discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)],
                    DiscoveryConfig(namespace=NS, **kwargs))

    def test_single_document_budget_rejected(self):
        with self.assertRaisesRegex(ValueError, 'document exceeds configured'):
            discover_ontology_from_corpus(FakeModel(), [CorpusSource('submission-001', self.sample)],
                DiscoveryConfig(namespace=NS, max_document_characters=10))

    def test_candidate_budget_rejected(self):
        with self.assertRaisesRegex(ValueError, 'candidate budget'):
            self._run_two_candidate_model()

    def _run_two_candidate_model(self):
        class TwoCandidates(FakeModel):
            def complete_json(self, messages, schema, name):
                first = super().complete_json(messages, schema, name)['concepts'][0]
                return {'concepts': [first, {**first, 'iri': NS + 'CoverageTwo'}]}
        return discover_ontology_from_corpus(TwoCandidates(), [CorpusSource('submission-001', self.sample)],
            DiscoveryConfig(namespace=NS, max_candidates_per_document=1))

    def test_invalid_quote_rejected(self):
        class Bad(FakeModel):
            def complete_json(self, messages, schema, name):
                value = super().complete_json(messages, schema, name)
                value['concepts'][0]['quote'] = 'invented evidence'
                return value
        with self.assertRaisesRegex(ValueError, 'evidence span'):
            discover_ontology_from_corpus(Bad(), [CorpusSource('submission-001', self.sample)], self.config)

if __name__ == '__main__':
    unittest.main()
