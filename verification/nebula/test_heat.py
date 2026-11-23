"""Offline controls for the fixture-only heat experiment."""
from math import exp
from unittest.mock import patch

import pytest

from verification.nebula.run_heat import (AUGUST, DENIED, EARLY, LATE, MARCH, MAX_NODES, READER, TIME,
                                          TOLERANCE, experiment, fixture, heat, partition, principal)


def test_heat_agrees_with_exact_two_node_walk_and_preserves_disconnected_mass():
    edges = {"a": ["b"], "b": ["a"], "isolated": [], "c": ["d"], "d": ["c"]}
    scores, check = heat(edges, {"a": 3.0, "isolated": 1.0})
    expected = (1 + exp(-2 * TIME)) / 2
    assert scores["a"] == pytest.approx(0.75 * expected, abs=TOLERANCE)
    assert scores["b"] == pytest.approx(0.75 * (1 - expected), abs=TOLERANCE)
    assert scores["isolated"] == pytest.approx(0.25, abs=TOLERANCE)
    assert scores["c"] == scores["d"] == 0
    assert check["mass_error"] <= check["tail_bound"] + 1e-14 < TOLERANCE
    assert heat(dict(reversed(list(edges.items()))), {"isolated": 1.0, "a": 3.0}) == (scores, check)
    assert heat(edges, {})[0] == {}
    with pytest.raises(ValueError):
        heat({i: [] for i in range(MAX_NODES + 1)}, {0: 1})


def test_authorization_precedes_fact_reads_and_dates_precede_graph_construction():
    with fixture() as (runtime, _):
        with patch.object(runtime.pipeline.store, "as_of_predicates", side_effect=AssertionError("unexpected read")) as read:
            with pytest.raises(PermissionError):
                partition(runtime, principal(DENIED), AUGUST, LATE)
            read.assert_not_called()
        versions = []
        for valid, known, expected in ((AUGUST, EARLY, "2000000"), (AUGUST, LATE, "3000000"), (MARCH, LATE, "2000000")):
            selected = partition(runtime, principal(READER), valid, known)
            limits = [fact for binding, fact in selected.candidates.values() if binding.name == "eachOccurrenceLimit"]
            assert len(limits) == 1 and limits[0].value["value"] == expected
            assert selected.business_edges == 2
            versions.append(limits[0].version_id)
        assert len(set(versions)) == 3  # the retained earlier interval has its own canonical version


def test_fixture_results_reproduce_and_report_controls_and_costs():
    report = experiment()
    assert report == experiment()
    assert report["relevance_cases"] == 7 and report["unrelated_controls"] == 1
    for row in report["cases"]:
        assert row["numerical"]["mass_error"] <= TOLERANCE
        assert row["term_scored_facts"] == row["candidates"] == 8
        assert row["numerical"]["edge_updates"] == row["numerical"]["steps"] * row["adjacency_entries"]
    unrelated = next(r for r in report["cases"] if r["case"] == "unrelated")
    assert unrelated["lexical"]["top_fields"] == unrelated["heat"]["top_fields"] == []
