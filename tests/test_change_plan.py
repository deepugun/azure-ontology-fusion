import json

import pytest

from ontology_fusion import change_plan as planner

PREFIX = """
@prefix ex: <https://example.org/insurance/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""
POLICY = PREFIX + "ex:Policy a owl:Class . ex:HasCoverage a owl:ObjectProperty . ex:a ex:HasCoverage ex:b ."
DOMAIN = "ex:HasCoverage rdfs:domain ex:Policy ."


def test_plan_compares_ground_implications_including_domain():
    plan = planner.run_plan(POLICY, POLICY + DOMAIN)
    metrics = plan["metrics"]
    assert metrics["triples_inserted"] == 1 and metrics["triples_deleted"] == 0
    assert metrics["conservative_under_rule_table"] is False
    assert metrics["new_consequences_over_old_signature"] == 2
    examples = plan["raw"]["new_over_old_signature_examples"]
    assert any(s.endswith('/a>') and p.endswith('#type>') and o.endswith('/Policy>') for s, p, o in examples)
    assert json.loads(json.dumps(plan)) == planner.run_plan(POLICY, POLICY + DOMAIN)


def test_removed_used_property_has_high_risk_and_scoped_blast_radius():
    metrics = planner.run_plan(POLICY, PREFIX + "ex:Policy a owl:Class .")["metrics"]
    assert metrics["risk_score"] == "high"
    assert metrics["conservativity_verdict"] == "undecided_not_an_extension"
    assert metrics["conservative_under_rule_table"] is None
    assert metrics["triples_affected"] == 2 and metrics["dependent_triples"] == 1


@pytest.mark.parametrize(("schema", "target"), [
    ("ex:HasCoverage owl:equivalentProperty ex:p .", ("a", "p", "b")),
    ("ex:HasCoverage owl:inverseOf ex:p .", ("b", "p", "a")),
    ("ex:HasCoverage a owl:SymmetricProperty .", ("b", "HasCoverage", "a")),
    ("ex:HasCoverage a owl:TransitiveProperty .", ("a", "HasCoverage", "c")),
    ("ex:A owl:equivalentClass ex:B .", ("a", "type", "B")),
])
def test_report_new_ground_fact_for_each_supported_owl_rule(schema, target):
    base = POLICY + 'ex:b ex:HasCoverage ex:c . ex:p a owl:ObjectProperty . ex:a a ex:A . ex:B a owl:Class .'
    plan = planner.run_plan(base, base + schema)
    assert plan["metrics"]["conservative_under_rule_table"] is False
    rows = plan["raw"]["new_over_old_signature_examples"]
    assert any(all(term.endswith('/' + name + '>') or term.endswith('#' + name + '>') for term, name in zip(row, target))
               for row in rows)


def test_changed_anonymous_definition_is_inconclusive_but_renamings_preserve_ground_delta():
    base = POLICY + "ex:Policy rdfs:subClassOf [ a owl:Restriction; owl:onProperty ex:HasCoverage ] ."
    candidate = PREFIX + "_:different owl:onProperty ex:HasCoverage ; a owl:Restriction . ex:Policy rdfs:subClassOf _:different ."
    extra = "ex:New a owl:Class ."
    report = planner.run_plan(base, candidate + POLICY + extra)
    assert report["metrics"]["triples_inserted"] == 1 and report["metrics"]["triples_deleted"] == 0
    assert report["metrics"]["conservativity_verdict"] == "undecided_unsupported_owl"
    assert 'http://www.w3.org/2002/07/owl#Restriction' in report["raw"]["unassessed_owl"]
    changed = planner.run_plan(base, base.replace('owl:onProperty ex:HasCoverage', 'owl:onProperty ex:Different'))
    assert changed["metrics"]["conservativity_verdict"] == "undecided_blank_node_comparison"
    assert changed["metrics"]["triples_deleted"] is None


def test_new_named_term_preserves_old_ground_consequences():
    metrics = planner.run_plan(POLICY, POLICY + "ex:New a owl:Class .")["metrics"]
    assert metrics["conservative_under_rule_table"] is True
    assert metrics["added_classes"] == 1 and metrics["risk_score"] == "low"


def test_exceeding_rule_limits_aborts_instead_of_returning_a_partial_verdict(monkeypatch):
    monkeypatch.setattr(planner, "MAX_RULE_MATCHES", 0)
    with pytest.raises(ValueError, match="rule match budget"):
        planner.run_plan(POLICY, POLICY + "ex:HasCoverage a owl:SymmetricProperty .")


def test_blank_node_symmetry_budget_gives_a_stable_undecided_verdict():
    def cycle(labels):
        return PREFIX + "\n".join(f"_:{a} ex:p _:{b} ." for a, b in zip(labels, labels[1:] + labels[:1]))
    for labels in ("ABCDEFG", "CBDAGFE"):
        metrics = planner.run_plan(cycle("abcdefg"), cycle(labels))["metrics"]
        assert metrics["conservativity_verdict"] == "undecided_blank_node_comparison"
        assert metrics["triples_inserted"] is None
