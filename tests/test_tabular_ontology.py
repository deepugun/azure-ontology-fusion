import csv
import json

import pytest
from rdflib import OWL, RDF, RDFS, URIRef, XSD

from ontology_fusion import tabular_ontology
from ontology_fusion.contracts import digest
from ontology_fusion.ontology import generate_ontology, parse_ttl
from ontology_fusion.tabular_ontology import scaffold_csv


NS = "https://example.org/table/"
CLASS = "Purchase Order"


def test_scaffold_classifies_observations_without_publishing_rows(tmp_path):
    source = tmp_path / "customer data.csv"
    with source.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Identifier", "Amount", "Valid", "Day", "Mixed", "Unobserved", "Text", "A/B", "A%2FB"])
        writer.writerow(["00012", "2", "true", "2026-05-14", "1", "", "private person, street", "1", "NA"])
        writer.writerow(["00013", "3.50", "false", "2026-11-22", "private note", " ", '"private"\naddress', "2", "null"])

    result = scaffold_csv(source, NS, CLASS, tmp_path / "draft")
    assert result["row_count"] == 2 and result["source_sha256"] == digest(source.read_bytes())
    assert result["class_iri"] == NS + "Purchase%20Order"
    fields = {field["header"]: field for field in result["columns"]}
    assert [field["datatype"] for field in result["columns"]] == [
        "string", "decimal", "boolean", "date", None, None, "string", "integer", "string"]
    assert fields["Mixed"]["observed_counts"] == {"integer": 1, "string": 1}
    assert fields["Unobserved"]["observed_counts"] == {"blank": 2}
    assert fields["A/B"]["iri"] != fields["A%2FB"]["iri"]
    ttl = tmp_path / "draft/ontology.ttl"
    report = tmp_path / "draft/columns.json"
    graph = parse_ttl(ttl.read_text())
    assert json.loads(report.read_text()) == result
    assert result["ontology_sha256"] == digest(ttl.read_bytes())
    assert list(graph.subjects(RDF.type, OWL.Class)) == [URIRef(result["class_iri"])]
    assert (URIRef(fields["Amount"]["iri"]), RDFS.range, XSD.decimal) in graph
    assert not list(graph.objects(URIRef(fields["Mixed"]["iri"]), RDFS.range))
    for path in (ttl, report):
        assert "private" not in path.read_text() and "00013" not in path.read_text()
    assert scaffold_csv(source, NS, CLASS, tmp_path / "again") == result
    generated = generate_ontology(ttl, tmp_path / "generated")
    assert generated["triple_count"] == len(graph)
    with pytest.raises(FileExistsError):
        scaffold_csv(source, NS, CLASS, tmp_path / "draft")


def test_empty_table_preserves_headers_without_guessing_types(tmp_path):
    source = tmp_path / "empty.csv"
    source.write_text("Ångström,Tag\n")
    report = scaffold_csv(source, "urn:example:", CLASS, tmp_path / "out")
    assert report["row_count"] == 0
    assert all(c["datatype"] is None and c["observed_counts"] == {} for c in report["columns"])


@pytest.mark.parametrize("content", [
    "", "A,A\n", "A,\n", "A, B\n", '"A\nB",C\n', "A,B\n1\n", "A\n1,2\n", 'A\n"unterminated',
])
def test_invalid_tables_have_no_partial_artifacts(tmp_path, content):
    source = tmp_path / "bad.csv"
    source.write_text(content)
    with pytest.raises(ValueError):
        scaffold_csv(source, NS, CLASS, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("limit,value", [("MAX_BYTES", 3), ("MAX_COLUMNS", 1), ("MAX_ROWS", 1)])
def test_inputs_over_budget_fail_without_sampling(tmp_path, monkeypatch, limit, value):
    source = tmp_path / "large.csv"
    source.write_text("a,b\n1,2\n3,4\n")
    monkeypatch.setattr(tabular_ontology, limit, value)
    with pytest.raises(ValueError):
        scaffold_csv(source, NS, CLASS, tmp_path / "out")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("namespace", ["relative", "https://example.org/table", "https://user@example.org/ns/"])
def test_namespace_must_be_unambiguous(tmp_path, namespace):
    with pytest.raises(ValueError):
        scaffold_csv(tmp_path / "unused", namespace, CLASS, tmp_path / "out")


def test_generate_carries_column_metadata_and_refuses_mismatched_companion(tmp_path):
    source = tmp_path / "private.csv"
    source.write_text("Name,Amount\nAlice Example,123456\n")
    table = tmp_path / "table"
    report = scaffold_csv(source, NS, CLASS, table)
    companion = table / "columns.json"
    generated = generate_ontology(table / "ontology.ttl", tmp_path / "vocabulary")
    assert generated["discovery_format"] == "csv_schema"
    assert generated["column_evidence"] == report
    assert generated["companion_sha256"] == digest(companion.read_bytes())
    assert "Alice Example" not in json.dumps(generated) and "123456" not in json.dumps(generated["column_evidence"]["columns"])
    report["columns"][0]["observed_counts"] = {"date": 1}
    companion.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="disagree"):
        generate_ontology(table / "ontology.ttl", tmp_path / "tampered")
    assert not (tmp_path / "tampered").exists()
