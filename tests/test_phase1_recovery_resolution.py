from ontology_fusion.contracts import Extraction, FieldObservation, digest
from ontology_fusion.entity_resolution import EntityRecord, propose_entity_matches
from ontology_fusion.extraction import recover_missing_fields
from ontology_fusion.ontology import OntologyBundle
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]


class RecoveryModel:
    def __init__(self, value='ABC-42', bad_span=False):
        self.value, self.bad_span, self.calls = value, bad_span, 0

    def complete_json(self, messages, schema, name):
        self.calls += 1
        payload = {field: {'value': None, 'quote': None, 'start': None, 'end': None}
                   for field in schema['properties']}
        field = next(iter(payload))
        if self.value is not None:
            payload[field] = {'value': self.value, 'quote': self.value,
                              'start': 100 if self.bad_span else 0,
                              'end': 106 if self.bad_span else len(self.value)}
        return payload


def sample():
    bundle = OntologyBundle.load(ROOT / 'ontology' / 'baseline')
    text = 'ABC-42 is the identifier.'
    fields = {f.name: FieldObservation(value=None, quote=None, start=None, end=None)
              for f in bundle.profile.fields}
    first = bundle.profile.fields[0].name
    extraction = Extraction(document_id='doc', source_sha256=digest(b'doc'),
                            markdown_sha256=digest(text.encode()), ontology_sha256=bundle.sha256,
                            fields=fields, errors=[f'{first}: required field absent'])
    return bundle, text, extraction, first


def test_recovery_is_grounded_and_clears_missing_error():
    bundle, text, extraction, first = sample()
    model = RecoveryModel()
    recovered = recover_missing_fields(model, text, extraction, bundle)
    assert recovered.fields[first].value == 'ABC-42'
    assert recovered.fields[first].quote == text[:6]
    assert not any(e == f'{first}: required field absent' for e in recovered.errors)
    assert model.calls == 1


def test_recovery_rejects_unverified_quote():
    bundle, text, extraction, first = sample()
    recovered = recover_missing_fields(RecoveryModel(bad_span=True), text, extraction, bundle)
    assert recovered.fields[first].value is None
    assert any('recovery evidence span failed' in e for e in recovered.errors)


def test_recovery_fails_closed_on_changed_source():
    bundle, text, extraction, _ = sample()
    with pytest.raises(ValueError, match='source or ontology'):
        recover_missing_fields(RecoveryModel(), text + ' changed', extraction, bundle)


def test_recovery_budget():
    bundle, text, extraction, _ = sample()
    with pytest.raises(ValueError, match='max_passes'):
        recover_missing_fields(RecoveryModel(), text, extraction, bundle, max_passes=5)


def test_resolution_exact_identifier_and_name_are_review_only():
    left = EntityRecord('doc1', 'Organization', 'Acme Inc', ('tax:123',))
    matches = propose_entity_matches(left, [
        EntityRecord('fabric1', 'Organization', 'Another name', ('tax:123',)),
        EntityRecord('fabric2', 'Organization', 'ACME, INC'),
        EntityRecord('fabric3', 'Coverage', 'Acme Inc', ('tax:123',)),
    ])
    assert [m.right_source_id for m in matches] == ['fabric1', 'fabric2']
    assert all(m.requires_review for m in matches)
    assert matches[0].score == 1.0 and matches[1].score < 1.0


def test_resolution_rejects_unscoped_ids_and_unbounded_candidates():
    left = EntityRecord('doc', 'Policy', 'ABC', ('123',))
    with pytest.raises(ValueError, match='namespaced'):
        propose_entity_matches(left, [EntityRecord('f', 'Policy', 'ABC')])
    with pytest.raises(ValueError, match='budget'):
        propose_entity_matches(EntityRecord('doc', 'Policy', 'ABC'), [EntityRecord('f', 'Policy', 'ABC')], max_candidates=0)
