"""Check the gateway-facing contract and limits at the HTTP boundary."""
import json
from pathlib import Path
import re
from types import SimpleNamespace

from fastapi.testclient import TestClient

from ontology_fusion.api import create_app
from ontology_fusion.runtime import create_runtime


ROOT = Path(__file__).resolve().parents[1]


def test_published_operations_enforce_declared_bearer_access_over_http():
    contract = json.loads((ROOT / "deploy/apim/openapi.json").read_text())
    assert contract["components"]["securitySchemes"]["EntraBearer"] == {
        "type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
    with TestClient(create_app(SimpleNamespace(local=False), verifier=object())) as client:
        for path, methods in contract["paths"].items():
            for method, operation in methods.items():
                if method not in {"get", "post", "put", "patch", "delete", "head", "options", "trace"}:
                    continue
                response = client.request(method, re.sub(r"\{[^}]+\}", "sample", path))
                if operation.get("security", contract.get("security", [])):
                    assert response.status_code == 401, (method, path)
                    assert response.headers["www-authenticate"] == "Bearer"
                else:
                    assert response.status_code == 200, (method, path)
                    media = response.headers["content-type"].split(";")[0]
                    assert media in operation["responses"]["200"]["content"], (method, path)


def test_non_json_representations_match_published_operations(tmp_path):
    contract = json.loads((ROOT / "deploy/apim/openapi.json").read_text())
    base = "/knowledge/{knowledge_base}/submissions/{submission_id}"
    upload_path = base + "/documents/{document_id}"
    upload = contract["paths"][upload_path]["put"]
    media = upload["requestBody"]["content"]
    assert {"application/pdf", "text/markdown", "application/octet-stream"} <= media.keys()
    assert all(media[name]["schema"]["format"] == "binary" for name in
               ("application/pdf", "text/markdown", "application/octet-stream"))
    graph_path = base + "/graph"
    graph = contract["paths"][graph_path]["get"]
    assert "text/turtle" in graph["responses"]["200"]["content"]

    runtime = create_runtime(ROOT, tmp_path)
    params = {"knowledge_base": "insurance", "submission_id": "submission-001", "document_id": "document-001"}
    try:
        with TestClient(create_app(runtime)) as client:
            response = client.put(upload_path.format(**params), headers={"Content-Type": "text/markdown"},
                                  content=(ROOT / "examples/submission/submission.md").read_bytes())
            assert response.status_code == 202
            assert response.headers["content-type"].split(";")[0] in upload["responses"]["202"]["content"]
            assert response.json()["status"] == "review_required"
            response = client.get(graph_path.format(**params), headers={"Accept": "text/turtle"},
                                  params={"valid_at": "2026-08-01T00:00:00Z", "known_at": "2026-11-20T00:00:00Z"})
            assert response.status_code == 200 and response.headers["content-type"].split(";")[0] == "text/turtle"
    finally:
        runtime.pipeline.store.close()


def test_reject_oversized_length_and_chunked_json_before_decoding():
    client = TestClient(create_app(SimpleNamespace(local=True)))
    response = client.post("/chat", content=b"{}", headers={"Content-Length": str(16 * 1024**2 + 1)})
    assert response.status_code == 413
    chunk = b" " * 1024**2
    response = client.post("/chat", content=(chunk for _ in range(17)), headers={"Content-Type": "application/json"})
    assert response.status_code == 413
