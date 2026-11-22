"""Promote a scoped OneLake Files run and graph projection to Delta tables.

Run the pure transformation locally with --output to inspect its records. In a
Fabric notebook with an attached existing Lakehouse, import this file and call
promote_to_delta(spark, build_tables(...)). No infrastructure is created here.
Select one projection_id AND apply valid/recorded filters to the assertion graph
metadata. History graphs are not a union of simultaneously true facts. This is
staging for ontology bindings, not an API
that auto-creates Fabric ontology bindings or a native Fabric Graph item.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

from rdflib import Dataset, URIRef

from ontology_fusion.contracts import Extraction, digest
from ontology_fusion.temporal import Scope


COMMON = [("id", "string"), ("tenant_id", "string"), ("knowledge_base_id", "string"), ("submission_id", "string")]
TABLE_COLUMNS = {
    "artifact_manifest": COMMON + [("run_id", "string"), ("kind", "string"), ("path", "string"), ("sha256", "string"), ("size_bytes", "long"), ("review_status", "string")],
    "extracted_fields": COMMON + [("run_id", "string"), ("field", "string"), ("value", "string"), ("quote", "string"), ("start", "long"), ("end", "long"), ("ontology_sha256", "string"), ("review_status", "string")],
    "graph_manifest": COMMON + [("projection_id", "string"), ("path", "string"), ("quad_count", "long")],
    "graph_nodes": COMMON + [("projection_id", "string"), ("iri", "string")],
    "graph_edges": COMMON + [("projection_id", "string"), ("graph", "string"), ("subject", "string"), ("predicate", "string"), ("object", "string")],
    "graph_literals": COMMON + [("projection_id", "string"), ("graph", "string"), ("subject", "string"), ("predicate", "string"), ("value", "string"), ("datatype", "string"), ("language", "string")],
}


def _read(path: Path, limit: int = 50 * 1024 * 1024) -> bytes:
    if path.stat().st_size > limit:
        raise ValueError("Staged file exceeds notebook processing limit")
    data = path.read_bytes()
    if len(data) > limit:
        raise ValueError("Staged file exceeds notebook processing limit")
    return data


def build_tables(run_directory: Path, history_nquads: Path | None = None) -> dict[str, list[dict]]:
    """Validate checksums and produce deterministic rows without a Spark runtime."""
    root = run_directory.resolve()
    candidate = json.loads(_read(root / "candidate.json"))
    body = dict(candidate)
    if digest({k: v for k, v in body.items() if k != "candidate_sha256"}) != body["candidate_sha256"]:
        raise ValueError("Staged candidate digest mismatch")
    scope = Scope(**candidate["scope"])
    scope_row = dict(candidate["scope"])
    raw, markdown = _read(root / "raw/source"), _read(root / "raw/content.md")
    if digest(raw) != candidate["source_sha256"] or digest(markdown) != candidate["markdown_sha256"]:
        raise ValueError("Staged raw or Markdown digest mismatch")
    extracted = Extraction.model_validate_json(_read(root / "extracted/fields.json"))
    if extracted.source_sha256 != candidate["source_sha256"] or extracted.markdown_sha256 != candidate["markdown_sha256"] or extracted.ontology_sha256 != candidate["ontology_sha256"]:
        raise ValueError("Staged extraction does not belong to this candidate")
    status = candidate["status"]
    if (root / "commit.json").exists():
        commit = json.loads(_read(root / "commit.json"))
        if commit["run_id"] != candidate["run_id"] or commit["status"] != "committed":
            raise ValueError("Invalid staged commit receipt")
        status = "committed"
    tables = {name: [] for name in TABLE_COLUMNS}
    for kind, relative in (("raw", "raw/source"), ("markdown", "raw/content.md"), ("content_understanding", "raw/content-understanding.json"), ("fields", "extracted/fields.json"), ("candidate", "candidate.json")):
        path = root / relative
        value = _read(path)
        tables["artifact_manifest"].append({**scope_row, "id": digest([scope.key, candidate["run_id"], relative]), "run_id": candidate["run_id"], "kind": kind,
            "path": str(path), "sha256": digest(value), "size_bytes": len(value), "review_status": status})
    for name, observation in sorted(extracted.fields.items()):
        tables["extracted_fields"].append({**scope_row, "id": digest([scope.key, candidate["run_id"], name]), "run_id": candidate["run_id"],
            "field": name, **observation.model_dump(), "ontology_sha256": extracted.ontology_sha256, "review_status": status})
    if history_nquads is None:
        return tables
    data = _read(history_nquads)
    projection = digest(data)
    dataset = Dataset(default_union=False)
    dataset.parse(data=data.decode(), format="nquads")
    graph_prefix = "urn:ontology-fusion:scope:" + scope.key + ":"
    nodes = set()
    quad_count = 0
    for subject, predicate, obj, graph in dataset.quads((None, None, None, None)):
        if not str(graph).startswith(graph_prefix):
            raise ValueError("Graph export contains a different scope")
        quad_count += 1
        if not isinstance(subject, URIRef) or not isinstance(predicate, URIRef):
            raise ValueError("Stable RDF identifiers are required for Delta graph bindings")
        nodes.add(str(subject))
        base = {**scope_row, "projection_id": projection, "graph": str(graph), "subject": str(subject), "predicate": str(predicate)}
        if isinstance(obj, URIRef):
            nodes.add(str(obj))
            row = {**base, "object": str(obj)}
            row["id"] = digest(row)
            tables["graph_edges"].append(row)
        else:
            if not hasattr(obj, "datatype"):
                raise ValueError("Blank graph values require reviewed skolemization")
            row = {**base, "value": str(obj), "datatype": str(obj.datatype) if obj.datatype else None, "language": obj.language}
            row["id"] = digest(row)
            tables["graph_literals"].append(row)
    tables["graph_nodes"] = [{**scope_row, "id": digest([scope.key, projection, iri]), "projection_id": projection, "iri": iri} for iri in sorted(nodes)]
    tables["graph_manifest"] = [{**scope_row, "id": digest([scope.key, projection]), "projection_id": projection, "path": str(history_nquads.resolve()), "quad_count": quad_count}]
    for table in tables.values():
        table.sort(key=lambda row: row["id"])
    return tables


def promote_to_delta(spark, tables: dict[str, list[dict]], *, table_prefix: str = "ontology_fusion") -> dict[str, int]:
    """Idempotently load application tables in an existing attached Lakehouse.

    Every row is keyed by scope plus artifact/run or projection identity. No
    mutable update of earlier graph projections occurs. A refresh after approval
    updates review_status for the same immutable extraction record only.
    """
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", table_prefix):
        raise ValueError("Use a safe lowercase table prefix")
    from delta.tables import DeltaTable
    from pyspark.sql.types import LongType, StringType, StructField, StructType
    types = {"string": StringType, "long": LongType}
    counts = {}
    for name, columns in TABLE_COLUMNS.items():
        rows = tables.get(name, [])
        counts[name] = len(rows)
        if not rows:
            continue
        if any(set(row) != {column for column, _ in columns} for row in rows):
            raise ValueError("Delta row schema differs from its reviewed table contract")
        schema = StructType([StructField(column, types[kind](), nullable=column not in ("id", "tenant_id", "knowledge_base_id", "submission_id")) for column, kind in columns])
        frame = spark.createDataFrame(rows, schema=schema)
        table = f"{table_prefix}_{name}"
        if not spark.catalog.tableExists(table):
            frame.write.format("delta").mode("errorifexists").saveAsTable(table)
        else:
            merge = DeltaTable.forName(spark, table).alias("target").merge(frame.alias("source"),
                "target.id = source.id AND target.tenant_id = source.tenant_id AND target.knowledge_base_id = source.knowledge_base_id AND target.submission_id = source.submission_id")
            if name in ("artifact_manifest", "extracted_fields"):
                merge = merge.whenMatchedUpdate(
                    condition="target.review_status <> 'committed' AND source.review_status = 'committed'",
                    set={"review_status": "source.review_status"},
                )
            merge.whenNotMatchedInsertAll().execute()
    return counts


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-directory", type=Path, required=True)
    parser.add_argument("--history-nquads", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="Inspectable JSON rows; does not require Spark")
    parser.add_argument("--execute-spark", action="store_true", help="Load Delta application tables using an existing Spark session")
    args = parser.parse_args(argv)
    tables = build_tables(args.run_directory, args.history_nquads)
    if args.execute_spark:
        from pyspark.sql import SparkSession
        spark = SparkSession.getActiveSession()
        if spark is None:
            raise RuntimeError("Run --execute-spark in an existing Fabric notebook Spark session")
        promote_to_delta(spark, tables)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(tables, indent=2, ensure_ascii=False))
    print(json.dumps({"mode": "delta_written" if args.execute_spark else "validated_records", "rows": {k: len(v) for k, v in tables.items()}}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
