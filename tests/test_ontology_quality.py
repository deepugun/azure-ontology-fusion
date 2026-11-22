from pathlib import Path

import pytest

from ontology_fusion.ontology_quality import run_quality


REPO = Path(__file__).resolve().parents[1]
PREFIXES = """
@prefix ex: <https://example.org/> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
"""


def test_baseline_has_no_editorial_findings():
    report = run_quality((REPO / "ontology/baseline/ontology.ttl").read_text())
    assert report["validation"] == {"ok": True, "triples": 51, "statements": 51}
    assert report["lint"]["status"] == "clean" and report["lint"]["issues"] == []


def test_class_and_property_findings_are_distinct_and_order_independent():
    statements = ["ex:X a owl:Class .", "ex:P a owl:DatatypeProperty .", "ex:X a rdfs:Class .", "ex:X a owl:Class ."]
    report = run_quality(PREFIXES + "\n".join(statements))
    assert run_quality(PREFIXES + "\n".join(reversed(statements))) == report
    assert report["validation"] == {"ok": True, "triples": 3, "statements": 4}
    lint = report["lint"]
    assert lint["issue_count"] == 4 and lint["status"] == "findings"
    assert lint["severity_counts"] == {"warning": 2, "info": 2}
    assert lint["rule_counts"] == {"missing_label": 1, "missing_comment": 1, "missing_domain": 1, "missing_range": 1}
    assert {issue["entity"] for issue in lint["issues"]} == {"<https://example.org/P>", "<https://example.org/X>"}
    assert all(issue["message"] for issue in lint["issues"])


def test_counts_expanded_collections_blank_nodes_and_duplicate_objects():
    report = run_quality(PREFIXES + '''
      ex:g ex:list ( "A" "B" ) .
      _:sample ex:q ex:other, ex:other ; ex:r ex:last .
      _:sample ex:q ex:other .
    ''')
    assert report["validation"] == {"ok": True, "triples": 7, "statements": 9}


def test_language_labels_definitions_anonymous_terms_and_property_ranges():
    report = run_quality(PREFIXES + '''
      ex:Animal a rdfs:Class ; skos:prefLabel "animal"@en ; skos:definition "an organism"@en .
      ex:parent a owl:ObjectProperty ; rdfs:domain ex:Animal ; rdfs:range ex:Animal .
      [] a owl:Class .
      ex:Z a owl:Class ; rdfs:label " " ; rdfs:comment ex:link .
    ''')
    assert [f["entity"] for f in report["lint"]["issues"]] == ["<https://example.org/Z>"] * 2


def test_relative_names_have_a_stable_document_base(tmp_path, monkeypatch):
    text = PREFIXES + '<Class> a owl:Class .'
    expected = run_quality(text)
    monkeypatch.chdir(tmp_path)
    assert run_quality(text) == expected


@pytest.mark.parametrize("text,reason", [
    ("a } b {", "invalid Turtle"),
    (PREFIXES + "ex:X owl:imports <https://example.org/other> .", "imports"),
    ("#" + "ø" * 2_500_000, "5 MB"),
], ids=["syntax", "external-import", "multibyte-size"])
def test_invalid_or_unsupported_inputs_fail(text, reason):
    with pytest.raises(ValueError, match=reason):
        run_quality(text)
