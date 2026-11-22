"""Regressions that byte equality with a regenerated specification cannot detect."""
from copy import deepcopy
import importlib.util
from pathlib import Path

import pytest


script = Path(__file__).resolve().parents[1] / "scripts/export_openapi.py"
spec = importlib.util.spec_from_file_location("api_export", script)
api_export = importlib.util.module_from_spec(spec)
spec.loader.exec_module(api_export)


def contract():
    return {"security": [{"EntraBearer": []}], "paths": {"/documents": {"put": {
        "operationId": "upload_document",
        "requestBody": {"content": {"application/pdf": {}}},
        "responses": {"202": {"content": {"application/json": {}}}},
    }}}}


def test_added_operations_and_optional_media_are_compatible():
    old = contract()
    new = deepcopy(old)
    new["paths"]["/index"] = {"get": {"operationId": "index", "responses": {"200": {}}}}
    new["paths"]["/documents"]["put"]["requestBody"]["content"]["text/markdown"] = {}
    assert api_export.compatibility_errors(old, new) == []


def test_replacing_or_renaming_public_operations_breaks_identity():
    old = contract()
    new = deepcopy(old)
    new["paths"]["/documents"]["post"] = new["paths"]["/documents"].pop("put")
    assert api_export.compatibility_errors(old, new) == ["PUT /documents was removed"]


def test_regenerated_contract_cannot_silently_change_existing_wire_contract():
    old = contract()
    new = deepcopy(old)
    op = new["paths"]["/documents"]["put"]
    op.update(operationId="ingest", security=[], requestBody={"required": True, "content": {}},
              responses={"200": {"content": {"application/json": {}}}})
    assert api_export.compatibility_errors(old, new) == [
        "PUT /documents changed operationId upload_document to ingest",
        "PUT /documents changed its security requirements",
        "PUT /documents now requires a request body",
        "PUT /documents dropped request media type application/pdf",
        "PUT /documents dropped HTTP 202",
    ]
    op["responses"]["202"] = {"content": {"text/plain": {}}}
    assert "PUT /documents dropped HTTP 202 media type application/json" in api_export.compatibility_errors(old, new)


@pytest.mark.parametrize("first,second", [("Upload__Doc", "upload-doc"), ("a" * 77, "a" * 76 + "b")])
def test_distinct_ids_that_apim_would_disambiguate_are_rejected(first, second):
    schema = contract()
    schema["paths"]["/documents"]["put"]["operationId"] = first
    schema["paths"]["/other"] = {"get": {"operationId": second}}
    assert "share APIM operation ID" in api_export.gateway_id_errors(schema)[0]
