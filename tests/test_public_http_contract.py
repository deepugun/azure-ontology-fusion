"""Check the gateway-facing contract and limits at the HTTP boundary."""
from types import SimpleNamespace

from fastapi.testclient import TestClient

from ontology_fusion.api import create_app


def test_only_shell_and_probe_are_anonymous_in_published_contract():
    schema = create_app(SimpleNamespace(local=True)).openapi()
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            expected = [] if method == "get" and path in {"/", "/healthz"} else [{"EntraBearer": []}]
            assert operation.get("security", []) == expected, (method, path)
    upload = schema["paths"]["/knowledge/{knowledge_base}/submissions/{submission_id}/documents/{document_id}"]["put"]
    assert "application/pdf" in upload["requestBody"]["content"]


def test_reject_oversized_length_and_chunked_json_before_decoding():
    client = TestClient(create_app(SimpleNamespace(local=True)))
    response = client.post("/chat", content=b"{}", headers={"Content-Length": str(16 * 1024**2 + 1)})
    assert response.status_code == 413
    chunk = b" " * 1024**2
    response = client.post("/chat", content=(chunk for _ in range(17)), headers={"Content-Type": "application/json"})
    assert response.status_code == 413
