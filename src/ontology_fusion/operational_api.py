"""Scoped fact reads, PostgreSQL graph rebuilds, and Fabric source reads."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from pydantic import Field

from .api_responses import CandidateResponse, FactQueryResponse, GraphExportReceipt
from .contracts import Contract
from .integrations.fabric_sql import COLUMNS, FabricSQLReader, sql_connection_factory
from .integrations.http import IntegrationError, azure_token_provider
from .pipeline import scoped
from .runtime import azure_credential
from .temporal import iso, utc


class FactTimes(Contract):
    valid_at: str
    known_at: str


class FabricPolicyRead(Contract):
    policy_number: str = Field(min_length=1, max_length=128)
    valid_at: str = Field(description="Business time at which the policy identity belongs to this submission.")


def _source_bindings(runtime):
    """Read the operator's approved mapping for the single SQL view supported by the adapter."""
    default = runtime.project / "ontology/baseline/fabric-bindings.json"
    path = Path(os.environ.get("FUSION_FABRIC_BINDINGS_FILE", str(default)))
    profile = runtime.pipeline.bundle.profile
    try:
        bindings = json.loads(path.read_text(encoding="utf-8"))
        columns = bindings["columns"]
        fields = {field.name for field in profile.fields}
        required = {field.name for field in profile.fields if field.required}
        if (bindings["source_view"] != "dbo.ontology_policy_coverage" or bindings["tenant_column"] != "tenant_id"
                or bindings["policy_column"] != "policy_number" or bindings["identity_field"] != profile.identity_field
                or not isinstance(columns, dict) or not set(columns) <= set(COLUMNS) - {"tenant_id"}
                or columns.get("policy_number") != profile.identity_field or len(set(columns.values())) != len(columns)
                or not required <= set(columns.values()) <= fields):
            raise ValueError("Fabric binding mismatch")
    except (OSError, KeyError, TypeError, ValueError):
        raise HTTPException(503, "Configure the reviewed Fabric source bindings for this ontology") from None
    return bindings


def register_operations(app: FastAPI, runtime, principal):
    base = "/knowledge/{knowledge_base}/submissions/{submission_id}"

    @app.get(base + "/facts", operation_id="query_facts", response_model=FactQueryResponse)
    def query_facts(knowledge_base: str, submission_id: str, query: Annotated[FactTimes, Query()], p=Depends(principal)):
        """Read approved fact versions and their evidence at both requested times."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        valid, known = iso(query.valid_at), iso(query.known_at)
        facts = runtime.pipeline.store.as_of(scope, valid_at=valid, known_at=known)
        return {"ontology": runtime.pipeline.bundle.describe(), "valid_at": valid, "known_at": known,
                "facts": [fact.to_dict() for fact in facts]}

    @app.post(base + "/graph/export", operation_id="export_rdf_graph", response_model=GraphExportReceipt)
    def export_rdf_graph(knowledge_base: str, submission_id: str, body: FactTimes, p=Depends(principal)):
        """Publish immutable RDF history and a time-sliced snapshot for this submission."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Read")
        return runtime.pipeline.project(scope, iso(body.valid_at), iso(body.known_at))

    @app.post(base + "/graph/rebuild", operation_id="rebuild_graph")
    def rebuild_graph(knowledge_base: str, submission_id: str, p=Depends(principal)):
        """Rebuild and atomically activate a projection of this submission's canonical facts."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Ingest")
        if runtime.postgres_connection_factory is None:
            raise HTTPException(503, "Graph rebuild requires a configured PostgreSQL runtime")
        return runtime.graph_projector(scope).rebuild(scope)

    @app.post(base + "/fabric/read", operation_id="read_fabric_policy", status_code=202,
              response_model=CandidateResponse)
    def read_fabric_policy(knowledge_base: str, submission_id: str, body: FabricPolicyRead, p=Depends(principal)):
        """Stage a current Fabric snapshot for a policy already approved in this submission."""
        scope = scoped(p, knowledge_base, submission_id, "Knowledge.Ingest")
        server, database = os.getenv("FABRIC_SQL_SERVER"), os.getenv("FABRIC_SQL_DATABASE")
        if runtime.local or not server or not database:
            raise HTTPException(503, "Fabric SQL requires a configured live source")
        pipe = runtime.pipeline
        bindings = _source_bindings(runtime)
        profile = pipe.bundle.profile
        identity = next(f.predicate for f in profile.fields if f.name == profile.identity_field)
        facts = pipe.store.as_of(scope, valid_at=utc(body.valid_at), known_at=pipe.clock())
        if not any(f.slot.predicate == identity and isinstance(f.value, dict)
                   and f.value.get("value") == body.policy_number for f in facts):
            raise HTTPException(409, "This submission needs an approved matching policy identity at the requested time")
        # The read adapter fixes the SQL/view/columns and binds tenant and policy as parameters.
        try:
            import pyodbc
            from azure.core.exceptions import AzureError
        except ImportError:
            raise HTTPException(503, "Fabric SQL integration dependencies are unavailable") from None
        credential = azure_credential()
        try:
            connect = sql_connection_factory(server, database, azure_token_provider(credential))
            reader = FabricSQLReader(connect)
            snapshot = reader.read_snapshot(scope.tenant_id, body.policy_number, knowledge_base=knowledge_base,
                                            submission_id=submission_id)
        except (AzureError, IntegrationError, pyodbc.Error):
            raise HTTPException(502, "The configured Fabric source could not supply a policy snapshot") from None
        finally:
            credential.close()
        return pipe.stage_fabric(p, knowledge_base, submission_id, snapshot, bindings)
