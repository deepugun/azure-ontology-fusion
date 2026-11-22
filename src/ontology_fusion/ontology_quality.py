"""Review Turtle syntax and the documentation of explicitly declared vocabulary."""
from __future__ import annotations

from collections import Counter

from rdflib import Graph, Literal, OWL, RDF, RDFS, SKOS, URIRef
from rdflib.exceptions import ParserError

FORMAT = "ontology-fusion/quality/v1"


class _CountingGraph(Graph):
    """Count Turtle parser emissions, including repeated statements, before set insertion."""

    def __init__(self):
        super().__init__()
        self.statements = 0

    def add(self, triple):
        self.statements += 1
        return super().add(triple)


def run_quality(candidate_ttl: str) -> dict:
    """Review named OWL/RDFS classes and declared OWL object and datatype properties."""
    if len(candidate_ttl.encode("utf-8")) > 5_000_000:
        raise ValueError("ontology exceeds configured 5 MB input budget")
    graph = _CountingGraph()
    try:
        # A stable document IRI resolves relative names consistently across machines.
        graph.parse(data=candidate_ttl, format="turtle", publicID="https://ontology.invalid/candidate.ttl")
    except (SyntaxError, ParserError, ValueError, IndexError, AssertionError) as exc:
        raise ValueError("Candidate is invalid Turtle") from exc
    if (None, OWL.imports, None) in graph:
        raise ValueError("external owl:imports must be vendored and reviewed before use")

    def named_terms(*kinds):
        return {term for kind in kinds for term in graph.subjects(RDF.type, kind) if isinstance(term, URIRef)}

    def has_text(term, predicates):
        return any(isinstance(value, Literal) and str(value).strip()
                   for predicate in predicates for value in graph.objects(term, predicate))

    issues = []

    def finding(term, rule, severity, message):
        issues.append({"entity": term.n3(), "type": rule, "severity": severity, "message": message})

    for term in named_terms(OWL.Class, RDFS.Class):
        if not has_text(term, (RDFS.label, SKOS.prefLabel)):
            finding(term, "missing_label", "warning", "Give this class a label using rdfs:label or skos:prefLabel.")
        if not has_text(term, (RDFS.comment, SKOS.definition)):
            finding(term, "missing_comment", "warning", "Explain this class using rdfs:comment or skos:definition.")

    for term in named_terms(OWL.DatatypeProperty, OWL.ObjectProperty):
        if (term, RDFS.domain, None) not in graph:
            finding(term, "missing_domain", "info", "Review which class this property applies to and declare its domain where appropriate.")
        if (term, RDFS.range, None) not in graph:
            finding(term, "missing_range", "info", "Review the allowed values for this property and declare its range where appropriate.")

    issues.sort(key=lambda issue: (issue["entity"], issue["type"]))
    return {
        "version": FORMAT,
        "validation": {"ok": True, "triples": len(graph), "statements": graph.statements},
        "lint": {
            "status": "findings" if issues else "clean",
            "issue_count": len(issues),
            "severity_counts": dict(sorted(Counter(issue["severity"] for issue in issues).items())),
            "rule_counts": dict(sorted(Counter(issue["type"] for issue in issues).items())),
            "issues": issues,
        },
    }
