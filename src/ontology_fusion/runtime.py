"""Composition root: isolated local replay or explicitly configured existing Azure services."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
from typing import Any, Callable

from .archive import LocalArchive
from .chat import ChatService
from .contracts import digest
from .fixtures import FixtureModel, LocalMarkdownParser
from .ontology import OntologyBundle
from .pipeline import Pipeline
from .temporal import SQLiteFactStore
from .temporal import Scope


def azure_credential():
    """Developer mode is explicit; hosted mode never falls through to developer credentials."""
    from azure.identity import AzureCliCredential, ManagedIdentityCredential
    mode = os.getenv("FUSION_CREDENTIAL_MODE", "managed")
    if mode == "developer":
        return AzureCliCredential(tenant_id=os.environ["ENTRA_TENANT_ID"])
    if mode != "managed":
        raise ValueError("FUSION_CREDENTIAL_MODE must be managed or developer")
    return ManagedIdentityCredential(client_id=os.getenv("AZURE_MANAGED_IDENTITY_CLIENT_ID") or None)


@dataclass
class Runtime:
    pipeline: Pipeline
    chat: ChatService
    local: bool
    data: Path
    project: Path
    postgres_connection_factory: Callable[[], Any] | None = None
    release_knowledge_base: str | None = None

    def __post_init__(self):
        if self.postgres_connection_factory is not None:
            self.chat.graph_projector_factory = self.graph_projector

    def graph_projector(self, authorized_scope: Scope):
        """Bind a PostgreSQL graph service to the scope already authorized by the caller."""
        if self.postgres_connection_factory is None:
            raise ValueError("PostgreSQL graph operations require a configured PostgreSQL connection")
        from .postgres_graph import PostgreSQLGraphProjector
        return PostgreSQLGraphProjector(self.postgres_connection_factory, self.pipeline.bundle,
                                        authorize_scope=lambda candidate: candidate == authorized_scope,
                                        include_future_closures=False)

    def iq_clients(self, api_token: str, request) -> dict:
        clients = {}
        if self.local:
            return clients
        foundry_kb = None
        if request.include_foundry_iq and os.getenv("FOUNDRY_IQ_ENDPOINT"):
            bindings = json.loads(os.getenv("FOUNDRY_IQ_KNOWLEDGE_BASES_JSON", "{}"))
            if not isinstance(bindings, dict) or not all(isinstance(kb, str) for kb in bindings.values()):
                raise ValueError("FOUNDRY_IQ_KNOWLEDGE_BASES_JSON must map application KB names to Search KB names")
            foundry_kb = bindings.get(request.knowledge_base)
        # Bind delegated clients to this caller. Foundry uses that identity to trim results and the app identity to query Search.
        wants_delegated = request.include_work_iq or request.include_fabric_iq or foundry_kb
        if wants_delegated and api_token and os.getenv("ENTRA_OBO_CLIENT_SECRET"):
            from .auth import obo_provider
            from .integrations.iq import FabricOntologyClient, RemoteMCPClient, WorkIQClient, FABRIC_ONTOLOGY_SCOPE
            delegated = obo_provider(api_token)
            if request.include_work_iq:
                clients["work_iq"] = WorkIQClient.for_user(delegated)
            if request.include_fabric_iq and os.getenv("FABRIC_ONTOLOGY_MCP_ENDPOINT"):
                tool = os.environ["FABRIC_ONTOLOGY_READ_TOOL"]
                remote = RemoteMCPClient(os.environ["FABRIC_ONTOLOGY_MCP_ENDPOINT"], delegated,
                    os.getenv("FABRIC_ONTOLOGY_SCOPE", FABRIC_ONTOLOGY_SCOPE), allowed_tools=frozenset({tool}))
                clients["fabric_iq"] = FabricOntologyClient(remote, read_only_tool=tool,
                    query_argument=os.environ["FABRIC_ONTOLOGY_QUERY_ARGUMENT"],
                    fixed_arguments=json.loads(os.getenv("FABRIC_ONTOLOGY_FIXED_ARGUMENTS", "{}")))
            if foundry_kb:
                from .integrations.foundry_iq import FoundryIQClient, GA_API, PREVIEW_API
                from .integrations.http import azure_token_provider
                version = os.getenv("FOUNDRY_IQ_API_VERSION", GA_API)
                if version not in (GA_API, PREVIEW_API):
                    raise ValueError("Unsupported FOUNDRY_IQ_API_VERSION")
                clients["foundry_iq"] = FoundryIQClient(
                    os.environ["FOUNDRY_IQ_ENDPOINT"], foundry_kb, azure_token_provider(azure_credential()),
                    preview=version == PREVIEW_API, user_token_provider=delegated)
        if request.public_web_query and os.getenv("WEB_IQ_APP_ID"):
            from .integrations.http import azure_token_provider
            from .integrations.web_iq import WebIQClient
            clients["web_iq"] = WebIQClient(azure_token_provider(azure_credential()), app_id=os.environ["WEB_IQ_APP_ID"])
        return clients


def create_runtime(project: Path, data: Path, *, live: bool = False) -> Runtime:
    project, data = project.resolve(), data.resolve()
    ontology_dir = Path(os.getenv("FUSION_ONTOLOGY_DIR", str(project / "ontology/baseline")))
    recovery_setting = os.getenv("FUSION_RECOVERY_PASSES", "0")
    if recovery_setting not in {"0", "1", "2", "3"}:
        raise ValueError("FUSION_RECOVERY_PASSES must be 0, 1, 2 or 3")
    recovery_passes = int(recovery_setting)
    bundle = OntologyBundle.load(ontology_dir)
    data.mkdir(parents=True, exist_ok=True)
    if not live:
        archive = LocalArchive(data / "artifacts")
        store = SQLiteFactStore(data / "facts.db")
        model = FixtureModel(json.loads((project / "examples/submission/expected-fields.json").read_text()))
        pipeline = Pipeline(bundle, archive, store, LocalMarkdownParser(), model, recovery_passes=recovery_passes)
        return Runtime(pipeline, ChatService(bundle, store, archive), True, data, project)
    from .integrations.content_understanding import API_VERSION, ContentUnderstandingClient
    from .integrations.foundry import FoundryClient
    from .integrations.http import azure_token_provider
    from .integrations.storage import AzureBlobStore, OneLakeFiles
    from .auth import verifier_from_env
    # Fail startup before processing any data if authentication/release configuration is incomplete.
    from .release_integrity import verify_release
    verifier = verifier_from_env()
    approved_kb = verify_release(ontology_dir, bundle, verifier.tenant)
    credential = azure_credential()
    token = azure_token_provider(credential)
    archive = AzureBlobStore.from_account_url(os.environ["AZURE_STORAGE_ACCOUNT_URL"], os.environ["AZURE_STORAGE_CONTAINER"], credential)
    backend = os.getenv("FUSION_CANONICAL_BACKEND", "postgres")
    if backend != "postgres":
        raise ValueError("PostgreSQL is the only supported live canonical backend")
    from .temporal import PostgreSQLFactStore
    from .horizondb import database_connector
    postgres_connection = database_connector(os.environ["FUSION_POSTGRES_DSN"], lambda: credential)
    store = PostgreSQLFactStore(postgres_connection)
    parser = ContentUnderstandingClient(os.environ["CONTENT_UNDERSTANDING_ENDPOINT"], token)
    model = FoundryClient(os.environ["AZURE_OPENAI_ENDPOINT"], os.environ["AZURE_OPENAI_DEPLOYMENT"], token)
    replica = None
    if os.getenv("ONELAKE_WORKSPACE_ID"):
        from azure.storage.filedatalake import DataLakeServiceClient
        service = DataLakeServiceClient("https://onelake.dfs.fabric.microsoft.com", credential=credential)
        replica = OneLakeFiles(service.get_file_system_client(os.environ["ONELAKE_WORKSPACE_ID"]), os.environ["ONELAKE_LAKEHOUSE_ID"])
    # Scope reusable conversions to the actual service, API version and the deployed analyzer configuration.
    revision = os.getenv("CONTENT_UNDERSTANDING_ANALYZER_REVISION")
    parser_revision = digest([os.environ["CONTENT_UNDERSTANDING_ENDPOINT"], API_VERSION, revision]) if revision else None
    pipeline = Pipeline(bundle, archive, store, parser, model, parser_revision=parser_revision,
        recovery_passes=recovery_passes, analyzer_id=os.getenv("CONTENT_UNDERSTANDING_ANALYZER_ID", "ontology-fusion-layout-v1"), replica=replica)
    return Runtime(pipeline, ChatService(bundle, store, archive, model), False, data, project, postgres_connection,
                   release_knowledge_base=approved_kb)
