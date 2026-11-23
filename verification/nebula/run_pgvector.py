"""Qualify exact pgvector ordering in an isolated schema seeded with the repository's approved fixture."""
import argparse
from dataclasses import asdict
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import psycopg
from psycopg import sql

from ontology_fusion.auth import demo_principal
from ontology_fusion.contracts import digest
from ontology_fusion.document_visibility import scoped
from ontology_fusion.temporal import Scope

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.demo_postgres_graph import apply_endorsement, isolated_schema, seed_sample  # noqa: E402


NS = "https://example.org/insurance/"
LIMIT = NS + "EachOccurrenceLimit"
AXES = {LIMIT: [1, 0.125, 0], NS + "GeneralAggregateLimit": [0, 1, 0], NS + "Currency": [0, 0, 1]}
MODEL = "fixed-qualification-vectors"
REVISION = "1"
VOCAB_SHA256 = digest(AXES)
QUERY = [1, 0, 0]
AUGUST = "2026-08-01T00:00:00Z"
BEFORE = "2026-11-10T00:00:00Z"
AFTER = "2026-11-20T00:00:00Z"


def content_digest(fact):
    return digest([fact.slot.to_dict(), fact.value, fact.ontology_version, [asdict(e) for e in fact.evidence]])


def vector_literal(values):
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError("The fixture requires exactly three numeric components")
    if any(type(v) not in (float, int) or not math.isfinite(v) for v in values):
        raise ValueError("Vector components must be finite numbers")
    return json.dumps(values, allow_nan=False)


def rank(connection, namespace, sample, principal, valid, known, *, query=QUERY, limit=3):
    scope = scoped(principal, sample.scope.knowledge_base_id, sample.scope.submission_id, "Knowledge.Read")
    encoded = vector_literal(query)
    if type(limit) is not int or not 1 <= limit <= 3:
        raise ValueError("Rank limit must be one to three")
    facts = sample.pipeline.store.as_of_predicates(scope, valid_at=valid, known_at=known, predicates=AXES)
    expected = {f.version_id: f for f in facts}
    if any(f.ontology_version != sample.pipeline.bundle.profile.version for f in facts):
        raise ValueError("This fixture expects all facts under the seeded release")
    # The store supplied a complete authorized snapshot. Only these immutable version/content pairs enter ranking.
    statement = sql.SQL("""
        WITH eligible AS MATERIALIZED (
            SELECT v.version_id, v.embedding
            FROM pg_temp.fact_vectors AS v
            JOIN unnest(%s::text[], %s::text[]) AS a(version_id, content_sha256)
              ON v.version_id=a.version_id AND v.content_sha256=a.content_sha256
            WHERE v.scope_key=%s AND v.model_id=%s AND v.model_revision=%s
              AND v.vocab_sha256=%s AND v.ontology_sha256=%s
        )
        SELECT version_id, embedding OPERATOR({ns}.<->) %s::{ns}.vector(3) AS distance
        FROM eligible ORDER BY distance, version_id COLLATE "C" LIMIT %s
    """).format(ns=sql.Identifier(namespace))
    rows = connection.execute(statement, (
        list(expected), [content_digest(f) for f in facts], scope.key, MODEL, REVISION, VOCAB_SHA256,
        sample.pipeline.bundle.sha256, encoded, limit,
    )).fetchall()
    return [(expected[version_id], distance) for version_id, distance in rows]


def run(dsn):
    principal = demo_principal()
    checks = []

    def check(name, condition):
        if not condition:
            raise ValueError(f"Qualification failed: {name}")
        checks.append(name)

    with psycopg.connect(dsn) as conn:
        server = conn.info.server_version
        extension = conn.execute("""
            SELECT n.nspname, e.extversion FROM pg_extension e JOIN pg_namespace n ON e.extnamespace=n.oid
            WHERE e.extname='vector'
        """).fetchone()
        if server // 10000 != 17 or not extension:
            raise ValueError("Use a disposable PostgreSQL 17 database with pgvector already installed")
        server_name = conn.execute("SHOW server_version").fetchone()[0]
    namespace, extension_version = extension
    with TemporaryDirectory(prefix="fusion-vectors-") as path, isolated_schema(dsn) as schema:
        sample = seed_sample(schema.connect, Path(path))
        apply_endorsement(sample)
        release = sample.pipeline.bundle.sha256
        history = [f for f in sample.pipeline.store.history(sample.scope) if f.slot.predicate in AXES]
        rows = [(sample.scope.key, f.version_id, content_digest(f), MODEL, REVISION, VOCAB_SHA256,
                 release, vector_literal(AXES[f.slot.predicate])) for f in history]
        original = next(f for f in history if f.slot.predicate == LIMIT and f.value["value"] == "2000000")
        pin = [sample.scope.key, original.version_id, content_digest(original), MODEL, REVISION, VOCAB_SHA256, release]
        # Every decoy would rank first by distance if its mismatched pin were ignored.
        other_version = next(f.version_id for f in history if f.slot.predicate == LIMIT and f.value["value"] == "3000000")
        foreign_scope = Scope("other-fixture-tenant", sample.scope.knowledge_base_id, sample.scope.submission_id)
        for i, decoy in enumerate((foreign_scope.key, other_version, "1" * 64, "other-model", "other-revision", "2" * 64, "3" * 64)):
            alternate = pin.copy()
            alternate[i] = decoy
            rows.append((*alternate, vector_literal(QUERY)))

        with schema.connect() as conn:
            conn.execute(sql.SQL("""
                CREATE TEMP TABLE fact_vectors (
                    scope_key text NOT NULL, version_id text NOT NULL, content_sha256 text NOT NULL,
                    model_id text NOT NULL, model_revision text NOT NULL, vocab_sha256 text NOT NULL,
                    ontology_sha256 text NOT NULL, embedding {}.vector(3) NOT NULL,
                    PRIMARY KEY(scope_key,version_id,content_sha256,model_id,model_revision,vocab_sha256,ontology_sha256)
                ) ON COMMIT DROP
            """).format(sql.Identifier(namespace)))
            insert = "INSERT INTO pg_temp.fact_vectors VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"
            conn.cursor().executemany(insert, rows)
            snapshots = []
            for name, valid, known, amount in (
                ("before_review", AUGUST, BEFORE, "2000000"), ("after_review", AUGUST, AFTER, "3000000"),
                ("before_effective", "2026-03-01T00:00:00Z", AFTER, "2000000"),
            ):
                ranked = rank(conn, namespace, sample, principal, valid, known)
                check(name, len(ranked) == 3 and ranked[0][0].slot.predicate == LIMIT
                      and ranked[0][0].value["value"] == amount and ranked[0][1] == 0.125)
                check(name + "_tie_order", ranked[1][1] == ranked[2][1]
                      and ranked[1][0].version_id < ranked[2][0].version_id)
                snapshots.append({"case": name, "valid_at": valid, "known_at": known, "limit_usd": amount,
                                  "ranked_version_ids": [f.version_id for f, _ in ranked]})
            # The pinned original may have been superseded by the paired Fabric review by BEFORE.
            # Exercise the full set of better-distance decoys while this particular version was eligible.
            pinned = rank(conn, namespace, sample, principal, AUGUST, original.recorded_from)
            check("wrong_pins_excluded_before_distance", pinned and pinned[0][0].version_id == original.version_id
                  and all(distance > 0 for _, distance in pinned))
            check("before_first_approval_empty", not rank(conn, namespace, sample, principal, AUGUST, "2026-10-01T00:00:00Z"))
            foreign = principal.model_copy(update={"tenant_id": foreign_scope.tenant_id})
            check("foreign_tenant_empty", not rank(conn, namespace, sample, foreign, AUGUST, AFTER))
            for name, denied in (("missing_reader_denied", principal.model_copy(update={"roles": frozenset()})),
                                 ("ungranted_kb_denied", principal.model_copy(update={"knowledge_bases": frozenset()}))):
                try:
                    rank(conn, namespace, sample, denied, AUGUST, AFTER)
                except PermissionError:
                    checks.append(name)
                else:
                    raise ValueError("Reader authorization was bypassed")
            conn.execute("TRUNCATE pg_temp.fact_vectors")
            conn.cursor().executemany(insert, reversed(rows))
            replay = rank(conn, namespace, sample, principal, AUGUST, AFTER)
            check("reverse_insertion_same_ranks", [f.version_id for f, _ in replay] == snapshots[1]["ranked_version_ids"])
            for name, invalid in (("wrong_query_dimension", [1, 0]), ("non_numeric_component", ["1", 0, 0]),
                                  ("non_finite_component", [1.0, float("nan"), 0])):
                try:
                    rank(conn, namespace, sample, principal, AUGUST, AFTER, query=invalid)
                except ValueError:
                    checks.append(name)
                else:
                    raise ValueError(f"Accepted invalid vector: {name}")
            try:
                with conn.transaction():
                    conn.execute(sql.SQL("SELECT %s::{}.vector(3)").format(sql.Identifier(namespace)), ("[1,2]",))
            except psycopg.DataError as exc:
                dimension_sqlstate = exc.sqlstate
                checks.append("database_rejects_wrong_dimension")
            else:
                raise ValueError("The database accepted the wrong vector dimension")
    return {"postgresql": server_name, "pgvector": extension_version, "extension_schema": namespace,
            "model": MODEL, "model_revision": REVISION, "vocabulary_sha256": VOCAB_SHA256, "ontology_sha256": release,
            "fixture_versions_with_vectors": len(history), "decoys": len(rows) - len(history),
            "scope_key": sample.scope.key, "dimension_error_sqlstate": dimension_sqlstate,
            "snapshots": snapshots, "checks_passed": len(checks), "checks": checks}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="New results JSON file. Default prints the report.")
    args = parser.parse_args()
    dsn = os.getenv("FUSION_TEST_POSTGRES_DSN")
    if not dsn:
        parser.error("Set FUSION_TEST_POSTGRES_DSN to an explicitly disposable PostgreSQL 17 database")
    if args.output and args.output.exists():
        parser.error("Choose a new output path")
    result = json.dumps(run(dsn), indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as report:
            report.write(result)
    else:
        print(result, end="")
