"""Describe a bounded CSV table as reviewable RDF vocabulary and column statistics."""
from __future__ import annotations

from collections import Counter
import csv
from datetime import date
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from urllib.parse import quote, urlsplit

from rdflib import Graph, Literal, OWL, RDF, RDFS, URIRef, XSD

from .contracts import digest
from .ontology import canonical_ttl
from .temporal import _iri


MAX_BYTES = 5_000_000
MAX_ROWS = 10_000
MAX_COLUMNS = 128
_INTEGER = re.compile(r"-?(?:0|[1-9][0-9]*)")
_DECIMAL = re.compile(r"-?(?:0|[1-9][0-9]*)\.[0-9]+")
_BLANK_POLICY = "Empty and whitespace-only cells have no observed datatype. Other text is literal."
_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def _label(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 128 or value != value.strip() or not value.isprintable():
        raise ValueError("Class and column labels must be 1–128 printable characters without surrounding whitespace")
    return value


def _lexical_type(value: str) -> str:
    if not value.strip():
        return "blank"
    if value in {"true", "false"}:
        return "boolean"
    if _INTEGER.fullmatch(value):
        return "integer"
    if _DECIMAL.fullmatch(value):
        return "decimal"
    if _DATE.fullmatch(value):
        try:
            date.fromisoformat(value)
            return "date"
        except ValueError:
            pass
    return "string"


def _datatype(counts: Counter) -> str | None:
    observed = set(counts) - {"blank"}
    if observed == {"integer", "decimal"}:
        return "decimal"
    if len(observed) == 1:
        return next(iter(observed))
    return None


def _render_schema(class_iri: URIRef, class_name: str, names: list[str], counts: list[Counter]) -> tuple[str, list]:
    graph = Graph()
    graph.add((class_iri, RDF.type, OWL.Class))
    graph.add((class_iri, RDFS.label, Literal(class_name)))
    columns = []
    for index, (header, observed) in enumerate(zip(names, counts, strict=True), start=1):
        iri = URIRef(_iri(f"{class_iri}/column/{quote(header, safe='')}"))
        graph.add((iri, RDF.type, OWL.DatatypeProperty))
        graph.add((iri, RDFS.domain, class_iri))
        graph.add((iri, RDFS.label, Literal(header)))
        datatype = _datatype(observed)
        if datatype:
            graph.add((iri, RDFS.range, XSD[datatype]))
        columns.append({"position": index, "header": header, "iri": str(iri), "datatype": datatype,
                        "observed_counts": dict(sorted(observed.items()))})

    return canonical_ttl(graph), columns


def read_column_evidence(path: Path, ttl: str) -> dict:
    """Check the companion against its vocabulary before carrying metadata into a generated draft."""
    with path.open("rb") as stream:
        raw = stream.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("CSV column evidence exceeds 1 MB")
    report = json.loads(raw)
    if not isinstance(report, dict):
        raise ValueError("Expected a CSV column evidence object")
    rows, columns = report.get("row_count"), report.get("columns")
    if (type(rows) is not int or not 0 <= rows <= MAX_ROWS or not isinstance(columns, list)
            or not 1 <= len(columns) <= MAX_COLUMNS):
        raise ValueError("Invalid row or column counts in CSV column evidence")
    source_sha = report.get("source_sha256")
    if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", source_sha):
        raise ValueError("Missing CSV source digest")
    names, counts = [], []
    for column in columns:
        if not isinstance(column, dict):
            raise ValueError("Invalid column evidence")
        names.append(_label(column.get("header")))
        observed = column.get("observed_counts")
        if (not isinstance(observed, dict) or set(observed) - {"blank", "integer", "decimal", "boolean", "date", "string"}
                or any(type(n) is not int or n < 1 for n in observed.values()) or sum(observed.values()) != rows):
            raise ValueError("CSV column observations do not account for the reported rows")
        counts.append(Counter(observed))
    if len(set(names)) != len(names):
        raise ValueError("CSV column headers must be unique")
    class_iri = URIRef(_iri(report.get("class_iri")))
    class_label = _label(report.get("class_label"))
    expected_ttl, expected_columns = _render_schema(class_iri, class_label, names, counts)
    expected = {"status": "review_required", "source_sha256": source_sha, "ontology_sha256": digest(ttl.encode()),
                "class_iri": str(class_iri), "class_label": class_label, "row_count": rows, "columns": expected_columns,
                "blank_policy": _BLANK_POLICY}
    if expected_ttl != ttl or report != expected:
        raise ValueError("CSV Turtle and column evidence disagree")
    return {"discovery_format": "csv_schema", "conflicts": [], "column_evidence": expected,
            "companion_sha256": digest(raw)}


def scaffold_csv(csv_path: Path, namespace: str, class_name: str, destination: Path) -> dict:
    """Write a Turtle vocabulary and a column-level evidence report, retaining no row values."""
    if destination.exists():
        raise FileExistsError("Choose a new output directory for the CSV draft")
    _iri(namespace)
    if len(namespace.encode()) > 1024:
        raise ValueError("CSV namespace exceeds 1024 UTF-8 bytes")
    parts = urlsplit(namespace)
    if parts.scheme in {"http", "https"}:
        valid_namespace = (parts.hostname and parts.username is None and parts.password is None
                           and not parts.query and not parts.fragment and namespace.endswith(("/", "#")))
    else:
        valid_namespace = parts.scheme == "urn" and namespace.endswith(":")
    if not valid_namespace:
        raise ValueError("Supply an absolute HTTP(S) namespace ending in / or #, or a URN namespace ending in :")

    class_iri = URIRef(_iri(namespace + quote(_label(class_name), safe="")))
    with csv_path.open("rb") as source:
        raw = source.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError(f"CSV exceeds {MAX_BYTES} bytes")
    records = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    try:
        headers = next(records, [])
        if not 1 <= len(headers) <= MAX_COLUMNS:
            raise ValueError(f"CSV requires 1–{MAX_COLUMNS} header columns")
        names = [_label(header) for header in headers]
        if len(set(names)) != len(names):
            raise ValueError("CSV column headers must be unique")
        counts = [Counter() for _ in names]
        rows = 0
        for row in records:
            rows += 1
            if rows > MAX_ROWS:
                raise ValueError(f"CSV exceeds {MAX_ROWS} rows")
            if len(row) != len(names):
                raise ValueError(f"CSV data row {rows} has {len(row)} columns, expected {len(names)}")
            for count, value in zip(counts, row, strict=True):
                count[_lexical_type(value)] += 1
    except csv.Error as exc:
        raise ValueError(f"Malformed or oversized CSV field near line {records.line_num}") from exc

    ttl, columns = _render_schema(class_iri, class_name, names, counts)
    report = {"status": "review_required", "source_sha256": digest(raw), "ontology_sha256": digest(ttl.encode()),
              "class_iri": str(class_iri), "class_label": class_name, "row_count": rows, "columns": columns,
              "blank_policy": _BLANK_POLICY}
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".table-draft-") as work:
        draft = Path(work) / "draft"
        draft.mkdir()
        (draft / "ontology.ttl").write_text(ttl, encoding="utf-8")
        (draft / "columns.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        draft.rename(destination)
    return report
