"""Operator-only F0062 qualification over one authorized, bitemporal RDF snapshot."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef, Variable, XSD

from ontology_fusion.auth import demo_principal, restrict_to_release, verifier_from_env
from ontology_fusion.contracts import digest
from ontology_fusion.extraction import matches_field
from ontology_fusion.pipeline import scoped
from ontology_fusion.runtime import create_runtime
from ontology_fusion.temporal import EntityHistoryLimit, iso


INS = Namespace("https://example.org/insurance/")
POLICY, COVERAGE = Variable("policy"), Variable("coverage")
BODY = ((POLICY, INS.HasCoverage, COVERAGE), (COVERAGE, INS.CoverageType, Literal("General Liability", datatype=XSD.string)))
HEAD = (POLICY, URIRef("urn:ontology-fusion:qualification:hasGeneralLiabilityCoverage"), COVERAGE)
RULE_SHA256 = "0b57686f00f5bfc1a656b90d4bc0a67aa8f91dc14599181ca88dd57a2464cf4f"
MAX_JOIN_MATCHES = 128
MAX_DERIVED = 32


class UnsupportedRule(ValueError):
    pass


class QualificationLimit(ValueError):
    pass


def terms(triple):
    return [t.n3() for t in triple]


def specification():
    return {"id": "gl-coverage-positive-join", "version": 1, "body": [terms(atom) for atom in BODY], "head": terms(HEAD)}


def check_rule(expected_digest):
    if expected_digest != RULE_SHA256 or digest(specification()) != RULE_SHA256:
        raise UnsupportedRule("Only the pinned GL coverage join is supported.")
    bound = {t for atom in BODY for t in atom if isinstance(t, Variable)}
    if any(not isinstance(atom[1], URIRef) for atom in (*BODY, HEAD)) or any(
            isinstance(t, Variable) and t not in bound for t in HEAD):
        raise UnsupportedRule("Rule predicates must be constant IRIs and head variables must be bound in the body.")


def _join(graph, versions):
    rows = [({}, ())]
    examined = 0
    for atom in BODY:
        next_rows = []
        for bindings, premises in rows:
            pattern = tuple(bindings.get(t) if isinstance(t, Variable) else t for t in atom)
            for triple in graph.triples(pattern):
                examined += 1
                if examined > MAX_JOIN_MATCHES:
                    raise QualificationLimit("Join match budget exceeded.")
                updated = bindings.copy()
                for term, value in zip(atom, triple):
                    if isinstance(term, Variable) and updated.setdefault(term, value) != value:
                        break
                else:
                    next_rows.append((updated, (*premises, triple)))
        rows = next_rows
    derived = {}
    for bindings, premises in rows:
        head = tuple(bindings[t] if isinstance(t, Variable) else t for t in HEAD)
        if head not in derived and len(derived) >= MAX_DERIVED:
            raise QualificationLimit("Derived triple budget exceeded.")
        derived[head] = {"triple": terms(head), "premises": [
            {"triple": terms(triple), "fact_version_ids": sorted(versions[triple])} for triple in premises]}
    return sorted(derived.values(), key=lambda result: result["triple"])


def qualify(runtime, principal, knowledge_base, submission_id, valid_at, known_at, rule_sha256):
    principal = restrict_to_release(principal, runtime.release_knowledge_base)
    scope = scoped(principal, knowledge_base, submission_id, "Knowledge.Read")
    valid, known = iso(valid_at), iso(known_at)
    check_rule(rule_sha256)
    pipeline = runtime.pipeline
    bundle = pipeline.bundle
    profile = bundle.profile
    binding = next((f for f in profile.fields if f.predicate == str(INS.CoverageType)), None)
    if (binding is None or (binding.domain, binding.datatype, binding.qualifiers) != (str(INS.Coverage), "string", {})
            or not any((r.domain, r.predicate, r.range) == (str(INS.Policy), str(INS.HasCoverage), str(INS.Coverage))
                       for r in profile.relationships)):
        raise UnsupportedRule("The serving extraction profile does not support the pinned rule terms.")
    try:
        facts = pipeline.store.as_of_predicates(scope, valid_at=valid, known_at=known,
                                                predicates=(str(INS.HasCoverage), str(INS.CoverageType)))
    except EntityHistoryLimit as exc:
        raise QualificationLimit("Scoped input exceeds the canonical snapshot budget.") from exc
    graph, versions = Graph(), {}
    for fact in facts:
        if fact.scope != scope:
            raise PermissionError("Canonical input scope mismatch.")
        if fact.ontology_version != profile.version or not fact.evidence or fact.slot.qualifiers:
            continue
        if fact.slot.predicate == str(INS.HasCoverage) and fact.slot.object_entity and fact.value in (None, fact.slot.object_entity):
            obj = URIRef(fact.slot.object_entity)
        elif fact.slot.predicate == str(INS.CoverageType) and matches_field(fact, binding):
            obj = Literal(fact.value["value"], datatype=XSD.string)
        else:
            continue
        triple = (URIRef(fact.slot.subject), URIRef(fact.slot.predicate), obj)
        graph.add(triple)
        versions.setdefault(triple, []).append(fact.version_id)
    snapshot = [{"triple": terms(t), "fact_version_ids": sorted(ids)} for t, ids in versions.items()]
    basis = {"scope": asdict(scope), "valid_at": valid, "known_at": known, "ontology_sha256": bundle.sha256,
             "inputs": sorted(snapshot, key=lambda row: row["triple"])}
    return {"status": "evaluated", "rule": specification(), "rule_sha256": rule_sha256, "snapshot": basis,
            "snapshot_sha256": digest(basis), "derived": _join(graph, versions)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--data", type=Path, required=True, help="Existing local application data directory")
    parser.add_argument("--knowledge-base", required=True)
    parser.add_argument("--submission-id", required=True)
    parser.add_argument("--valid-at", required=True)
    parser.add_argument("--known-at", required=True)
    parser.add_argument("--rule-sha256", required=True)
    parser.add_argument("--live", action="store_true", help="Use configured Azure runtime and verified API bearer")
    args = parser.parse_args(argv)
    if not args.live and not (args.data / "facts.db").is_file():
        parser.error("--data must contain an existing synthetic facts.db")
    try:
        principal = verifier_from_env().verify(os.environ.get("ENTRA_API_BEARER_TOKEN", "")) if args.live else demo_principal()
        runtime = create_runtime(args.project, args.data, live=args.live)
        try:
            report = qualify(runtime, principal, args.knowledge_base, args.submission_id,
                             args.valid_at, args.known_at, args.rule_sha256)
        finally:
            if runtime.local:
                runtime.pipeline.store.close()
    except (UnsupportedRule, QualificationLimit) as exc:
        status = "unsupported_rule" if isinstance(exc, UnsupportedRule) else "resource_limit"
        print(json.dumps({"status": status, "reason": str(exc)}))
        return 2
    except PermissionError:
        print(json.dumps({"status": "access_denied"}))
        return 3
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
