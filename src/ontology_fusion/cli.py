"""Application commands. Resources must already exist; no infrastructure is provisioned."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path

from .application_profile import validate_application_profile
from .auth import demo_principal, restrict_to_release, verifier_from_env
from .contracts import ChatRequest, FeedbackRequest, OntologyReviewRecord, ReviewRecord
from .demo import run_demo
from .extraction import discover_corpus
from .discovery import CorpusSource, DiscoveryConfig, discover_ontology_from_corpus
from .ontology import OntologyBundle, generate_ontology, proposals_to_ttl, reconcile_ttl, release_bundle
from .pipeline import scoped
from .runtime import azure_credential, create_runtime


def emit(value):
    from dataclasses import asdict, is_dataclass
    if is_dataclass(value):
        value = asdict(value)
    print(json.dumps(value, indent=2, ensure_ascii=False))


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", type=Path, default=Path.cwd())
    p.add_argument("--data", type=Path, default=Path(".local/demo"))
    p.add_argument("--live", action="store_true", help="Use configured Azure services; default is local replay")
    sub = p.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="Run the one-submission local end-to-end rehearsal")
    demo.add_argument("--output", type=Path, default=Path(".local/demo"))
    sub.add_parser("doctor", help="Report configuration presence, never secret values")
    validate = sub.add_parser("validate", help="Validate ontology/profile and emit generated contracts")
    validate.add_argument("--ontology", type=Path, default=Path("ontology/baseline"))
    validate.add_argument("--output", type=Path, default=Path(".local/validation"))
    serve = sub.add_parser("serve", help="Start API and evidence chatbot")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    analyzer = sub.add_parser("create-analyzer", help="Create an application analyzer in an existing CU resource")
    analyzer.add_argument("--definition", type=Path, default=Path("config/content-analyzer.json"))
    ingest = sub.add_parser("ingest", help="Preserve raw source, parse Markdown and extract candidate fields")
    ingest.add_argument("--document", type=Path, required=True)
    ingest.add_argument("--content-type", default="application/pdf")
    ingest.add_argument("--document-id", required=True)
    fabric = sub.add_parser("fabric-ingest", help="Stage one captured Fabric row using reviewed column bindings")
    fabric.add_argument("--snapshot", type=Path, required=True)
    fabric.add_argument("--bindings", type=Path, default=Path("ontology/baseline/fabric-bindings.json"))
    read = sub.add_parser("fabric-read", help="Read a bounded, parameterized Fabric SQL snapshot and stage for review")
    read.add_argument("--policy-number", required=True)
    read.add_argument("--bindings", type=Path, default=Path("ontology/baseline/fabric-bindings.json"))
    approve = sub.add_parser("approve", help="Approve/reject the exact staged candidate digest")
    approve.add_argument("--run-id", required=True)
    approve.add_argument("--digest", required=True)
    approve.add_argument("--decision", choices=["approve", "reject"], required=True)
    approve.add_argument("--rationale", required=True)
    correction = sub.add_parser("correct", help="Stage a source-grounded fact correction for review")
    correction.add_argument("--run-id", required=True)
    correction.add_argument("--field", required=True)
    correction.add_argument("--value", required=True)
    correction.add_argument("--quote", required=True)
    correction.add_argument("--valid-from", required=True)
    correction.add_argument("--feedback-id")
    project = sub.add_parser("project", help="Build a bitemporal RDF graph projection")
    project.add_argument("--valid-at", required=True)
    project.add_argument("--known-at", required=True)
    for child in [ingest, fabric, read, approve, correction, project]:
        child.add_argument("--knowledge-base", required=True)
        child.add_argument("--submission-id", required=True)
    chat = sub.add_parser("chat", help="Send a structured chat request JSON")
    chat.add_argument("--request", type=Path, required=True)
    feedback = sub.add_parser("feedback", help="Persist feedback for a returned answer")
    feedback.add_argument("--request", type=Path, required=True)
    discover = sub.add_parser("discover", help="Infer evidence-grounded ontology proposals with configured Azure model")
    discover.add_argument("--markdown", type=Path, required=True)
    discover.add_argument("--source-id", required=True)
    discover.add_argument("--output", type=Path, required=True)
    multi = sub.add_parser("discover-corpus", help="Discover reviewable ontology extensions from a directory of Markdown files")
    multi.add_argument("--corpus", type=Path, required=True)
    multi.add_argument("--namespace", required=True)
    multi.add_argument("--approved-ttl", type=Path)
    multi.add_argument("--min-sources", type=int, default=1)
    multi.add_argument("--output", type=Path, required=True)
    table = sub.add_parser("discover-table", help="Propose vocabulary from a CSV column schema")
    table.add_argument("--csv", type=Path, required=True)
    table.add_argument("--namespace", required=True)
    table.add_argument("--class-name", required=True)
    table.add_argument("--output", type=Path, required=True)
    for name, help_text in (("review-change", "Plan a vocabulary change and record the rule steps for its RDFS conclusions"),
                            ("verify-change", "Check a saved review against both bundles and verify its certificate")):
        change = sub.add_parser(name, help=help_text)
        change.add_argument("--base", type=Path, required=True, help="Baseline ontology bundle directory")
        change.add_argument("--candidate", type=Path, required=True, help="Candidate ontology bundle directory")
        if name == "review-change":
            change.add_argument("--output", type=Path, required=True, help="New review directory")
        else:
            change.add_argument("--review-dir", type=Path, required=True)
            change.add_argument("--expected-sha256", help="Compare with a previously recorded review digest")
    generate = sub.add_parser("generate-ontology", help="Assemble a reviewable vocabulary and optional extraction bundle")
    generate.add_argument("--discovery", type=Path, required=True, help="Discovery proposals, discovery/reconciliation report or Turtle")
    generate.add_argument("--base-ttl", type=Path, help="Existing ontology to extend")
    generate.add_argument("--fabric-ttl", type=Path, help="Fabric ontology export to reconcile")
    generate.add_argument("--profile", type=Path, help="Explicit extraction profile for the submission workflow")
    generate.add_argument("--output", type=Path, required=True, help="New draft directory")
    reconcile = sub.add_parser("reconcile", help="Compare corpus TTL with exported Fabric TTL, preserving complete IRIs")
    reconcile.add_argument("--corpus", type=Path, required=True)
    reconcile.add_argument("--fabric", type=Path, required=True)
    reconcile.add_argument("--output", type=Path, required=True)
    release = sub.add_parser("release", help="Publish a reviewed immutable ontology bundle directory")
    release.add_argument("--ontology", type=Path, required=True)
    release.add_argument("--base", type=Path, help="Baseline bundle used for the optional change review")
    release.add_argument("--change-review", type=Path, help="Review directory bound to the steward approval")
    release.add_argument("--review", type=Path, required=True)
    release.add_argument("--conflicts", type=Path, required=True)
    release.add_argument("--knowledge-base", required=True)
    release.add_argument("--output", type=Path, required=True)
    for name in ["dispatch", "worker-once"]:
        worker = sub.add_parser(name, help="Use an existing Service Bus queue for graph projection events")
        worker.add_argument("--knowledge-base", required=True)
        worker.add_argument("--submission-id", required=True)
        if name == "worker-once":
            worker.add_argument("--projection", choices=["rdf", "postgres"], default="rdf",
                                help="postgres requires application schema 004; rdf preserves the existing export worker")
    for name in ["graph-rebuild", "graph-snapshot", "graph-neighbors"]:
        graph = sub.add_parser(name, help="Use the scoped PostgreSQL graph projection")
        graph.add_argument("--knowledge-base", required=True)
        graph.add_argument("--submission-id", required=True)
        if name != "graph-rebuild":
            graph.add_argument("--valid-at", required=True)
            graph.add_argument("--known-at", required=True)
        if name == "graph-snapshot":
            graph.add_argument("--subject")
            graph.add_argument("--limit", type=int, default=500)
        if name == "graph-neighbors":
            graph.add_argument("--start-iri", required=True)
            graph.add_argument("--predicate", action="append", required=True)
            graph.add_argument("--max-depth", type=int, default=2)
            graph.add_argument("--max-nodes", type=int, default=200)
            graph.add_argument("--max-edges", type=int, default=500)
    return p


def main(argv=None):
    p = parser()
    args = p.parse_args(argv)
    if args.command == "demo":
        if args.live:
            p.error("demo is an explicit offline replay; use ingest for live services")
        emit(run_demo(args.project, args.output))
        return 0
    if args.command == "doctor":
        names = ["CONTENT_UNDERSTANDING_ENDPOINT", "AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT",
                 "AZURE_STORAGE_ACCOUNT_URL", "AZURE_STORAGE_CONTAINER", "FUSION_POSTGRES_DSN", "FUSION_DATABASE_TARGET",
                 "ENTRA_TENANT_ID", "ENTRA_API_AUDIENCE", "KNOWLEDGE_ACCESS_JSON", "FUSION_ONTOLOGY_DIR",
                 "FABRIC_SQL_SERVER", "FABRIC_SQL_DATABASE", "ONELAKE_WORKSPACE_ID", "ONELAKE_LAKEHOUSE_ID",
                 "FOUNDRY_IQ_ENDPOINT", "FOUNDRY_IQ_KNOWLEDGE_BASES_JSON", "FOUNDRY_IQ_API_VERSION", "FUSION_RECOVERY_PASSES",
                 "ENTRA_OBO_CLIENT_SECRET", "FABRIC_ONTOLOGY_MCP_ENDPOINT", "WEB_IQ_APP_ID", "SERVICE_BUS_NAMESPACE", "SERVICE_BUS_QUEUE"]
        emit({"configuration_present": {name: bool(os.getenv(name)) for name in names}, "network_checks": "not_performed"})
        return 0
    if args.command == "validate":
        bundle = OntologyBundle.load(args.ontology)
        validate_application_profile(bundle.profile)
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "extraction.schema.json").write_text(json.dumps(bundle.extraction_schema(), indent=2))
        (args.output / "shapes.ttl").write_text(bundle.shapes().serialize(format="turtle"))
        emit(bundle.describe())
        return 0
    if args.command == "discover-table":
        from .tabular_ontology import scaffold_csv
        emit(scaffold_csv(args.csv, args.namespace, args.class_name, args.output))
        return 0
    if args.command in {"review-change", "verify-change"}:
        from .change_review import review_change, verify_change
        base = OntologyBundle.load(args.base)
        candidate = OntologyBundle.load(args.candidate)
        if args.command == "review-change":
            checksum = review_change(base, candidate, args.output)
        else:
            checksum = verify_change(base, candidate, args.review_dir, args.expected_sha256)
        emit({"base_sha256": base.sha256, "candidate_sha256": candidate.sha256, "change_review_sha256": checksum})
        return 0
    if args.command == "generate-ontology":
        report = generate_ontology(args.discovery, args.output, base_ttl=args.base_ttl,
                                   fabric_ttl=args.fabric_ttl, profile_path=args.profile)
        emit({k: report[k] for k in ("status", "triple_count", "candidate_sha256")})
        return 1 if report["conflicts"] else 0
    if args.command == "discover-corpus":
        if not args.live:
            p.error("discover-corpus requires --live and a configured Foundry deployment; offline tests use an injected model")
        from .integrations.foundry import FoundryClient
        from .integrations.http import azure_token_provider
        corpus_files = sorted(args.corpus.glob("*.md"))
        if not corpus_files:
            p.error("corpus must contain at least one Markdown file")
        credential = azure_credential()
        model = FoundryClient(os.environ["AZURE_OPENAI_ENDPOINT"], os.environ["AZURE_OPENAI_DEPLOYMENT"], azure_token_provider(credential))
        try:
            report = discover_ontology_from_corpus(
                model, [CorpusSource(f.name, f.read_text()) for f in corpus_files],
                DiscoveryConfig(namespace=args.namespace, min_distinct_sources=args.min_sources),
                approved_ttl=args.approved_ttl.read_text() if args.approved_ttl else "",
            )
        finally:
            model.close()
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "discovery.json").write_text(json.dumps(report.to_dict(), indent=2))
        (args.output / "extensions.ttl").write_text(report.proposed_ttl)
        emit(report.coverage)
        return 1 if report.conflicts else 0
    if args.command == "reconcile":
        result = reconcile_ttl(args.corpus.read_text(), args.fabric.read_text())
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "proposal.ttl").write_text(result["ttl"])
        (args.output / "reconciliation.json").write_text(json.dumps(result, indent=2))
        emit({"conflicts": len(result["conflicts"]), "projection_review_items": len(result["fabric_projection_review"]), "output": str(args.output)})
        return 1 if result["conflicts"] else 0
    principal = verifier_from_env().verify(os.environ["ENTRA_API_BEARER_TOKEN"]) if args.live and args.command != "serve" else demo_principal()
    if args.command == "release":
        bundle = OntologyBundle.load(args.ontology)
        reports = [args.conflicts]
        draft_report = args.ontology / "generation.json"
        if draft_report.exists() and draft_report.resolve() != args.conflicts.resolve():
            reports.append(draft_report)
        conflicts = []
        for path in reports:
            record = json.loads(path.read_text())
            if isinstance(record, dict):
                if "candidate_sha256" in record or "discovery_format" in record:
                    if record.get("candidate_sha256") != bundle.sha256:
                        raise ValueError("generation report does not identify this exact release candidate")
                record = record["conflicts"]
            if not isinstance(record, list):
                raise ValueError("release requires a list of conflicts or a review report")
            conflicts.extend(record)
        emit(release_bundle(bundle, OntologyReviewRecord.model_validate_json(args.review.read_text()),
                            principal, args.knowledge_base, args.output, conflicts,
                            base=OntologyBundle.load(args.base) if args.base else None, change_review_dir=args.change_review))
        return 0
    if args.command in {"create-analyzer", "discover", "fabric-read", "dispatch", "worker-once",
                        "graph-rebuild", "graph-snapshot", "graph-neighbors"} and not args.live:
        p.error(f"{args.command} requires --live and configured existing Azure services")
    if args.live or args.command == "serve":
        from .telemetry import configure_telemetry
        configure_telemetry()
    runtime = create_runtime(args.project, args.data, live=args.live)
    if args.live and args.command not in {"serve", "discover"}:
        principal = restrict_to_release(principal, runtime.release_knowledge_base)
    pipe = runtime.pipeline
    if args.command == "serve":
        if not args.live and args.host not in ("127.0.0.1", "localhost", "::1"):
            p.error("local replay must bind to loopback")
        from .api import create_app
        import uvicorn
        uvicorn.run(create_app(runtime), host=args.host, port=args.port)
    elif args.command == "create-analyzer":
        principal.require("Knowledge.Ingest", next(iter(principal.knowledge_bases), ""))
        emit(pipe.parser.create_analyzer(pipe.analyzer_id, json.loads(args.definition.read_text())))
    elif args.command == "ingest":
        emit(pipe.stage(principal, args.knowledge_base, args.submission_id, args.document_id, args.document.read_bytes(), args.content_type))
    elif args.command == "fabric-ingest":
        emit(pipe.stage_fabric(principal, args.knowledge_base, args.submission_id, json.loads(args.snapshot.read_text()), json.loads(args.bindings.read_text())))
    elif args.command == "fabric-read":
        from .integrations.fabric_sql import FabricSQLReader, sql_connection_factory
        from .integrations.http import azure_token_provider
        scoped(principal, args.knowledge_base, args.submission_id, "Knowledge.Ingest")
        reader = FabricSQLReader(sql_connection_factory(os.environ["FABRIC_SQL_SERVER"], os.environ["FABRIC_SQL_DATABASE"], azure_token_provider(azure_credential())))
        snapshot = reader.read_snapshot(principal.tenant_id, args.policy_number, knowledge_base=args.knowledge_base, submission_id=args.submission_id)
        emit(pipe.stage_fabric(principal, args.knowledge_base, args.submission_id, snapshot, json.loads(args.bindings.read_text())))
    elif args.command == "approve":
        emit(pipe.approve(principal, args.knowledge_base, args.submission_id, args.run_id,
                         ReviewRecord(candidate_sha256=args.digest, decision=args.decision, rationale=args.rationale)))
    elif args.command == "correct":
        emit(pipe.stage_correction(principal, args.knowledge_base, args.submission_id, args.run_id,
            args.field, args.value, args.quote, args.valid_from, args.feedback_id))
    elif args.command == "project":
        scope = scoped(principal, args.knowledge_base, args.submission_id, "Knowledge.Read")
        emit(pipe.project(scope, args.valid_at, args.known_at))
    elif args.command == "chat":
        request = ChatRequest.model_validate_json(args.request.read_text())
        scoped(principal, request.knowledge_base, request.submission_id, "Knowledge.Read")
        clients = runtime.iq_clients(os.getenv("ENTRA_API_BEARER_TOKEN", ""), request)
        try:
            emit(asyncio.run(runtime.chat.answer(principal, request, **clients)).model_dump())
        finally:
            for source in ("foundry_iq", "web_iq"):
                if clients.get(source):
                    clients[source].close()
    elif args.command == "feedback":
        emit(runtime.chat.feedback(principal, FeedbackRequest.model_validate_json(args.request.read_text())))
    elif args.command in {"graph-rebuild", "graph-snapshot", "graph-neighbors"}:
        role = "Knowledge.Ingest" if args.command == "graph-rebuild" else "Knowledge.Read"
        scope = scoped(principal, args.knowledge_base, args.submission_id, role)
        projector = runtime.graph_projector(scope)
        if args.command == "graph-rebuild":
            emit(projector.rebuild(scope))
        elif args.command == "graph-snapshot":
            emit(projector.snapshot(scope, valid_at=args.valid_at, known_at=args.known_at,
                                    subject=args.subject, limit=args.limit))
        else:
            emit(projector.neighbors(scope, start_iri=args.start_iri, predicates=tuple(args.predicate),
                                     valid_at=args.valid_at, known_at=args.known_at,
                                     max_depth=args.max_depth, max_nodes=args.max_nodes, max_edges=args.max_edges))
    elif args.command == "discover":
        proposals = discover_corpus(pipe.model, args.markdown.read_text(), args.source_id, pipe.bundle.profile.namespace)
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / "proposals.json").write_text(json.dumps([p.model_dump() for p in proposals], indent=2))
        (args.output / "corpus.ttl").write_text(proposals_to_ttl(proposals))
        emit({"status": "review_required", "concept_count": len(proposals)})
    elif args.command in {"dispatch", "worker-once"}:
        from azure.servicebus import ServiceBusClient, ServiceBusReceiveMode
        from .worker import OutboxDispatcher, GraphProjector, ProjectionWorker
        scope = scoped(principal, args.knowledge_base, args.submission_id, "Knowledge.Ingest")
        credential = azure_credential()
        with ServiceBusClient(os.environ["SERVICE_BUS_NAMESPACE"], credential) as client:
            if args.command == "dispatch":
                with client.get_queue_sender(queue_name=os.environ["SERVICE_BUS_QUEUE"]) as sender:
                    emit({"sent": OutboxDispatcher(pipe.store, sender).dispatch(scope)})
            else:
                with client.get_queue_receiver(queue_name=os.environ["SERVICE_BUS_QUEUE"], receive_mode=ServiceBusReceiveMode.PEEK_LOCK, prefetch_count=0) as receiver:
                    projector = (runtime.graph_projector(scope) if args.projection == "postgres" else
                                 GraphProjector(pipe.store, pipe.replica or pipe.archive, ontology=pipe.bundle.graph))
                    def authorized_worker_scope(event_scope):
                        if event_scope != scope:
                            return False
                        scoped(principal, args.knowledge_base, args.submission_id, "Knowledge.Ingest")
                        return True

                    worker = ProjectionWorker(receiver, projector, authorize_scope=authorized_worker_scope)
                    try:
                        emit(worker.run_once())
                    finally:
                        worker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
