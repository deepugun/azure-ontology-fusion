"""Azure and Microsoft IQ adapters; cloud calls are opt-in and injectable."""

from .content_understanding import ContentUnderstandingClient, markdown_from_result
from .foundry import FoundryClient
from .foundry_iq import FoundryIQClient
from .http import IntegrationError, TokenProvider, azure_token_provider
from .storage import AzureBlobStore, OneLakeFiles
from .web_iq import WebIQClient

__all__ = [
    "AzureBlobStore", "ContentUnderstandingClient", "FoundryClient", "FoundryIQClient",
    "IntegrationError", "OneLakeFiles", "TokenProvider", "WebIQClient",
    "azure_token_provider", "markdown_from_result",
]
