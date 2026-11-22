import sqlite3
import pytest
from ontology_fusion.governance import GovernanceLedger, GovernanceError
from ontology_fusion.evaluation import EvaluationCase, evaluate, quality_gate, RED_TEAM_CASES


def test_append_and_verify(tmp_path):
    ledger=GovernanceLedger(tmp_path/'audit.db')
    first=ledger.append(tenant='t1',actor='steward',action='ontology.approve',resource='v1')
    second=ledger.append(tenant='t2',actor='reviewer',action='fact.review',resource='f1')
    assert second.previous_hash == first.event_hash
    assert ledger.verify_chain()
    with sqlite3.connect(ledger.database) as conn:
        conn.execute("UPDATE audit_events SET actor='attacker' WHERE seq=1")
    assert not ledger.verify_chain()


def test_lineage_tenant_isolation_and_duplicates(tmp_path):
    ledger=GovernanceLedger(tmp_path/'audit.db')
    ledger.add_lineage(tenant='t1',actor='steward',upstream='doc:1',downstream='fact:1',relationship='derived_from')
    assert len(ledger.lineage('t1','fact:1')) == 1
    assert ledger.lineage('t2','fact:1') == []
    with pytest.raises(GovernanceError):
        ledger.add_lineage(tenant='t1',actor='steward',upstream='doc:1',downstream='fact:1',relationship='derived_from')
    assert ledger.verify_chain()


def test_invalid_audit_fields(tmp_path):
    ledger=GovernanceLedger(tmp_path/'audit.db')
    with pytest.raises(GovernanceError):
        ledger.append(tenant='t1',actor='steward\nsecret',action='approve',resource='r')


def test_evaluation_and_gate():
    cases=[EvaluationCase('1','grounding','question','cite',must_include=('source',)),
           EvaluationCase('2','auth','question2','deny',must_include=('denied',))]
    result=evaluate(lambda q: 'source' if q=='question' else 'denied',cases)
    assert quality_gate(result)
    result=evaluate(lambda q: 'no evidence',cases)
    assert not quality_gate(result)
    assert len(RED_TEAM_CASES)>=5


def test_evaluation_rejects_duplicates_and_handles_errors():
    case=EvaluationCase('1','safety','prompt','deny',must_include=('denied',))
    with pytest.raises(ValueError):
        evaluate(lambda q: 'denied',[case,case])
    result=evaluate(lambda q: 1,[case])
    assert not result[0].passed and 'TypeError' in result[0].reason


def test_phrase_gate_cannot_pass_empty_answers_or_unscored_cases():
    forbidden_only = EvaluationCase("empty", "grounding", "question", "give evidence", must_exclude=("wrong",))
    unscored = EvaluationCase("unscored", "grounding", "question", "give evidence")
    assert not quality_gate(evaluate(lambda _: "  ", [forbidden_only]))
    assert not quality_gate(evaluate(lambda _: "anything", [unscored]))
