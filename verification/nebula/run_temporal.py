"""Run matched temporal fixtures against two local Git checkouts on disposable PostgreSQL."""

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import platform
import time
from uuid import uuid4

BEGIN = "2026-01-01T00:00:00Z"
ENDORSE = "2026-06-01T00:00:00Z"
CORRECT = "2026-06-10T00:00:00Z"
END = "2026-07-01T00:00:00Z"
K1, K2, K3 = "2026-01-10T16:00:00Z", "2026-06-14T15:00:00Z", "2026-07-10T15:00:00Z"
A, B, C = "2000000", "5000000", "3000000"
POSTGRES_IMAGE = "postgres:17@sha256:223efeb196329b55b3b9a13db144956411dbc18e727e59f681c3e0aede6475cf"
WRITES = [(A, BEGIN, None, K1), (B, ENDORSE, None, K2), (C, CORRECT, END, K3)]


def stamp(value, delta=0):
    return (datetime.fromisoformat(value.replace("Z", "+00:00")) + timedelta(microseconds=delta)).isoformat()


VALID = [
    stamp(BEGIN, -1),
    stamp(BEGIN),
    stamp(ENDORSE, -1),
    stamp(ENDORSE),
    stamp(CORRECT, -1),
    stamp(CORRECT),
    stamp(END, -1),
    stamp(END),
    "2027-01-01T00:00:00+00:00",
]
KNOWN = [
    stamp(K1, -1),
    stamp(K1),
    stamp(K2, -1),
    stamp(K2),
    stamp(K3, -1),
    stamp(K3),
    "2030-01-01T00:00:00+00:00",
]


def expectation(valid, known):
    valid, known = datetime.fromisoformat(valid), datetime.fromisoformat(known)
    if known < datetime.fromisoformat(K1) or valid < datetime.fromisoformat(BEGIN):
        return None
    if known >= datetime.fromisoformat(K3) and datetime.fromisoformat(
        CORRECT
    ) <= valid < datetime.fromisoformat(END):
        return C
    if known >= datetime.fromisoformat(K2) and valid >= datetime.fromisoformat(ENDORSE):
        return B
    return A


def db_url(name):
    return f"postgresql://postgres:comparison-only@127.0.0.1:{os.environ['COMPARE_LOOPBACK_PORT']}/{name}"


def fusion(root):
    sys.path.insert(0, str(root / "src"))
    import psycopg
    from fastapi.testclient import TestClient
    from ontology_fusion.api import create_app
    from ontology_fusion.api_assurance import _FixtureVerifier
    from ontology_fusion.runtime import create_runtime
    from ontology_fusion.temporal import (
        Evidence,
        FactInput,
        FactSlot,
        PostgreSQLFactStore,
        Scope,
        TemporalConflict,
    )

    url = db_url("fusion_comparison")
    with psycopg.connect(url) as connection:
        connection.execute((root / "sql/002_postgresql_canonical_facts.sql").read_text())
    store = PostgreSQLFactStore(lambda: psycopg.connect(url))
    scope = Scope("fixture-a", "insurance", "policy-001")
    slot = FactSlot("urn:policy:001", "urn:concept:aggregate-limit", {"currency": "USD"})
    with tempfile.TemporaryDirectory() as scratch:
        runtime = create_runtime(root, Path(scratch))
        runtime.pipeline.store.close()
        runtime.pipeline.store = store
        runtime.local = False
        runtime.release_knowledge_base = "insurance"
        with TestClient(create_app(runtime, _FixtureVerifier())) as client:

            def proposal(index, record, target=slot):
                value, start, end, known = record
                quote = "USD " + value
                evidence = Evidence(
                    f"document-{index}", "text:0", quote, hashlib.sha256(quote.encode()).hexdigest()
                )
                return FactInput(
                    target, {"amount": value, "currency": "USD"}, start, end, (evidence,), "comparison/1"
                )

            for i, row in enumerate(WRITES):
                store.commit(
                    scope, proposal(i, row), recorded_at=row[-1], command_id=f"write-{i}", expected_revision=i
                )

            amounts, statuses = [], Counter()
            for known in KNOWN:
                row = []
                for valid in VALID:
                    response = client.get(
                        "/knowledge/insurance/submissions/policy-001/facts",
                        headers={"Authorization": "Bearer reader"},
                        params={"valid_at": valid, "known_at": known},
                    )
                    assert response.status_code == 200, response.text
                    facts = response.json()["facts"]
                    assert len(facts) <= 1
                    statuses["HTTP 200 value" if facts else "HTTP 200 empty collection"] += 1
                    row.append(facts[0]["value"]["amount"] if facts else None)
                amounts.append(row)
            history = store.history(scope)
            shape = [
                len(history),
                sum(v.recorded_to is None for v in history),
                sum(v.derived_from is not None for v in history),
                len(store.pending_outbox(scope)),
            ]
            try:
                store.commit(
                    scope,
                    proposal(2, WRITES[-1]),
                    recorded_at=stamp(K3, 1),
                    command_id="stale",
                    expected_revision=1,
                )
            except TemporalConflict:
                stale = "rejected"
            else:
                stale = "accepted"
            try:
                invalid = proposal(2, (C, CORRECT, CORRECT, K3))
                store.commit(
                    scope, invalid, recorded_at=stamp(K3, 2), command_id="empty", expected_revision=3
                )
            except ValueError:
                empty = "rejected"
            else:
                empty = "accepted"
            unchanged = shape[0] == len(store.history(scope)) and shape[3] == len(store.pending_outbox(scope))
            fresh = FactSlot("urn:policy:replay", slot.predicate, slot.qualifiers)
            first = proposal(0, WRITES[0], fresh)
            replay1 = store.commit(
                scope, first, recorded_at=K1, command_id="exact-replay", expected_revision=0
            )
            replay2 = store.commit(
                scope, first, recorded_at=K1, command_id="exact-replay", expected_revision=0
            )
            replay = {
                "same_commit": replay1.event_id == replay2.event_id,
                "new_versions": len(store.history(scope)) - shape[0] - 1,
                "new_outbox_events": len(store.pending_outbox(scope)) - shape[3] - 1,
            }
            review_scope = Scope("fixture-a", "insurance", "submission-001")
            base = "/knowledge/insurance/submissions/submission-001"
            upload = client.put(
                base + "/documents/submission-001",
                content=(root / "examples/submission/submission.md").read_bytes(),
                headers={"Authorization": "Bearer ingester", "Content-Type": "text/markdown"},
            )
            assert upload.status_code == 202 and not upload.json()["errors"], upload.text
            candidate = upload.json()
            review = {
                "decision": "approve",
                "candidate_sha256": candidate["candidate_sha256"],
                "rationale": "Checked this synthetic submission and its supporting quotes.",
            }
            path = base + "/reviews/" + candidate["run_id"]
            r1 = client.post(path, json=review, headers={"Authorization": "Bearer reviewer"})
            assert r1.status_code == 200 and r1.json()["status"] == "committed", r1.text
            counts_before = [len(store.history(review_scope)), len(store.pending_outbox(review_scope))]
            r2 = client.post(path, json=review, headers={"Authorization": "Bearer reviewer"})
            assert r2.status_code == 200 and r2.json()["status"] == "committed", r2.text
            counts_after = [len(store.history(review_scope)), len(store.pending_outbox(review_scope))]
            http_replay = {
                "http": [r1.status_code, r2.status_code],
                "same_receipt": r1.json() == r2.json(),
                "same_version_ids": r1.json()["version_ids"] == r2.json()["version_ids"],
                "first_versions_and_outbox": counts_before,
                "new_versions": counts_after[0] - counts_before[0],
                "new_outbox_events": counts_after[1] - counts_before[1],
            }
    return dict(
        amounts=amounts,
        responses=statuses,
        history_shape=shape,
        stale=stale,
        http_replay=http_replay,
        empty_range=empty,
        unchanged_after_refusals=unchanged,
        replay=replay,
    )


async def nebula(root):
    sys.path[:0] = [str(root)] + [str(path) for path in (root / "engine").glob("*/*/src")]
    url = db_url("nebula_comparison")
    os.environ["BRAIN_DATABASE_URL"] = url.replace("postgresql:", "postgresql+psycopg:")
    import psycopg
    from alembic import command
    from engine.tests.fixtures.temporal import harness as h

    with psycopg.connect(url, autocommit=True) as db:
        db.execute("CREATE EXTENSION btree_gist")
    command.upgrade(h.configuration(), "head")
    world = h.TemporalWorld(url)
    try:
        slot = await world.slot()
        ids = []
        for i, (value, start, end, known) in enumerate(WRITES):
            args = {
                "start": h.bound(start, zone="UTC"),
                "received": stamp(known, -1),
                "evidence": [world.evidence()],
            }
            if end:
                args.update(end_state="BOUNDED", end=h.bound(end, zone="UTC"))
            if ids:
                args["expected_current"] = ids[-1]
            body = world.body(h.money(value), **args)
            result = await world.commit_at(slot, body, known)
            ids.append(result.fact_version_ids[-1])
        amounts, statuses = [], Counter()
        for known in KNOWN:
            row = []
            for valid in VALID:
                response = await world.read(slot, valid, known)
                if response.status_code == 404:
                    amount = None
                    statuses["HTTP 404"] += 1
                else:
                    assert response.status_code == 200, response.text
                    amount = response.json()["value"]["value"]["amount"]
                    statuses["HTTP 200 value"] += 1
                row.append(amount)
            amounts.append(row)
        shape = list(
            world.rows(
                """
            SELECT count(*), count(*) FILTER(WHERE upper_inf(recorded)),
                   count(*) FILTER(WHERE split_of_version_id IS NOT NULL),
                   (SELECT count(*) FROM outbox_event)
            FROM canonical_fact_version WHERE slot_id = %s""",
                slot,
            )[0]
        )
        stale_response = await world.post(
            slot, world.body(h.money(C), start=h.bound(CORRECT, zone="UTC"), expected_current=ids[0])
        )
        empty_response = await world.post(
            slot,
            world.body(
                h.money(C),
                start=h.bound(CORRECT, zone="UTC"),
                end_state="BOUNDED",
                end=h.bound(CORRECT, zone="UTC"),
            ),
        )
        unchanged = shape[0] == len(world.versions(slot)) and shape[3] == world.scalar(
            "SELECT count(*) FROM outbox_event"
        )
        fresh = await world.slot()
        repeat = world.body(h.money(A), start=h.bound(BEGIN, zone="UTC"), evidence=[world.evidence()])
        r1 = await world.post(fresh, repeat)
        assert r1.status_code == 201, r1.text
        before = world.scalar("SELECT count(*) FROM outbox_event")
        r2 = await world.post(fresh, repeat)
        replay = {
            "http": [r1.status_code, r2.status_code],
            "same_commit": r1.json()["commit_id"] == r2.json().get("commit_id"),
            "new_versions": len(world.versions(fresh)) - 1,
            "new_outbox_events": world.scalar("SELECT count(*) FROM outbox_event") - before,
        }
        return dict(
            amounts=amounts,
            responses=statuses,
            history_shape=shape,
            stale=f"{stale_response.status_code} {stale_response.json().get('code')}",
            empty_range=f"{empty_response.status_code} {empty_response.json().get('code')}",
            unchanged_after_refusals=unchanged,
            replay=replay,
        )
    finally:
        await world.close()


def run(args):
    name = "fusion-nebula-temporal-" + uuid4().hex[:12]
    # Only these settings and the disposable port reach either product subprocess.
    env = {
        "PATH": os.defpath,
        "LANG": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
    }

    def docker(*params, **kwargs):
        return subprocess.run(["docker", *params], check=True, text=True, **kwargs)

    docker(
        "run",
        "--detach",
        "--pull",
        "never",
        "--name",
        name,
        "-e",
        "POSTGRES_PASSWORD=comparison-only",
        "-p",
        "127.0.0.1::5432",
        args.image,
        stdout=subprocess.DEVNULL,
    )
    try:
        for _ in range(60):
            state = subprocess.run(
                ["docker", "exec", name, "pg_isready", "-U", "postgres", "-h", "127.0.0.1"],
                capture_output=True,
            )
            if state.returncode == 0:
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("Disposable PostgreSQL did not become ready")
        env["COMPARE_LOOPBACK_PORT"] = (
            docker("port", name, "5432/tcp", capture_output=True).stdout.strip().split(":")[-1]
        )
        pg_version = (
            docker("exec", name, "psql", "-U", "postgres", "-Atc", "SHOW server_version", capture_output=True)
            .stdout.strip()
            .split()[0]
        )
        image_digest = docker(
            "image", "inspect", args.image, "--format", "{{index .RepoDigests 0}}", capture_output=True
        ).stdout.strip()
        outputs = {}
        for side, root, python in [
            ("fusion", args.fusion_root, args.fusion_python),
            ("nebula", args.nebula_root, args.nebula_python),
        ]:
            docker("exec", name, "createdb", "-U", "postgres", side + "_comparison")
            output = subprocess.check_output(
                [python, Path(__file__).resolve(), side, "--" + side + "-root", root],
                cwd=root,
                env=env,
                text=True,
            )
            outputs[side] = json.loads(output)
        expected = [[expectation(valid, k) for valid in VALID] for k in KNOWN]
        for side, result in outputs.items():
            result["matching_cells"] = sum(
                actual == want
                for row, oracle in zip(result["amounts"], expected, strict=True)
                for actual, want in zip(row, oracle, strict=True)
            )
        row_results = []
        for i, known in enumerate(KNOWN):
            for j, valid in enumerate(VALID):
                row_results.append(
                    {
                        "valid_at": valid,
                        "known_at": known,
                        "expected_usd": expected[i][j],
                        "fusion_usd": outputs["fusion"]["amounts"][i][j],
                        "nebula_usd": outputs["nebula"]["amounts"][i][j],
                    }
                )
        summary = {
            side: {key: value for key, value in result.items() if key != "amounts"}
            for side, result in outputs.items()
        }
        for result in summary.values():
            total, active, split, outbox = result.pop("history_shape")
            result["history"] = {
                "total_versions": total,
                "currently_known_versions": active,
                "split_remainders": split,
                "outbox_events": outbox,
            }
        return {
            "contract": "matched-temporal-comparison/v1",
            "unit": "USD",
            "source_revisions": {
                side: subprocess.check_output(
                    ["git", "-C", root, "rev-parse", "HEAD"], text=True, stderr=subprocess.DEVNULL
                ).strip()
                for side, root in [("fusion", args.fusion_root), ("nebula", args.nebula_root)]
            },
            "postgresql": {"version": pg_version, "image": args.image, "digest": image_digest},
            "writes": [
                {"usd": amount, "valid_from": begin, "valid_to": end, "recorded_at": known}
                for amount, begin, end, known in WRITES
            ],
            "rows": row_results,
            **summary,
        }
    finally:
        docker("rm", "-fv", name, stdout=subprocess.DEVNULL)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("run", "fusion", "nebula"), nargs="?", default="run")
    parser.add_argument(
        "--fusion-root", type=Path, default=Path.cwd(), help="Fusion checkout (default: current directory)"
    )
    parser.add_argument(
        "--nebula-root", type=Path, help="Separate Nebula checkout at the revision in README.md"
    )
    parser.add_argument("--fusion-python", type=Path, help="Fusion interpreter with its locked dependencies")
    parser.add_argument(
        "--nebula-python", type=Path, help="Nebula Python 3.13 interpreter with its separate dependencies"
    )
    parser.add_argument(
        "--image",
        default=POSTGRES_IMAGE,
        help="Locally available PostgreSQL image (default: pinned PostgreSQL 17)",
    )
    args = parser.parse_args()
    if args.mode in {"run", "nebula"} and args.nebula_root is None:
        parser.error("--nebula-root must point to the separate upstream checkout")
    args.fusion_root = args.fusion_root.resolve()
    args.fusion_python = (args.fusion_python or args.fusion_root / ".venv/bin/python").absolute()
    if args.nebula_root:
        args.nebula_root = args.nebula_root.resolve()
        args.nebula_python = (args.nebula_python or args.nebula_root / ".venv/bin/python").absolute()
    if args.mode == "fusion":
        data = fusion(args.fusion_root)
    elif args.mode == "nebula":
        data = asyncio.run(nebula(args.nebula_root))
    else:
        data = run(args)
    if args.mode != "run":
        data["python"] = platform.python_version()
    print(json.dumps(data, indent=2))
    if args.mode == "run":
        for side in ("fusion", "nebula"):
            result = data[side]
            if (
                result["matching_cells"] != len(VALID) * len(KNOWN)
                or result["history"]
                != {
                    "total_versions": 6,
                    "currently_known_versions": 4,
                    "split_remainders": 3,
                    "outbox_events": 3,
                }
                or not result["unchanged_after_refusals"]
            ):
                raise SystemExit(1)
        if (
            data["fusion"]["stale"] != "rejected"
            or data["fusion"]["empty_range"] != "rejected"
            or data["nebula"]["stale"] != "409 stale_version"
            or data["nebula"]["empty_range"] != "422 end_state_invalid"
        ):
            raise SystemExit(1)
