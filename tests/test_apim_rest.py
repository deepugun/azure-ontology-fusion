"""Local checks for the REST gateway policy and management-plane update order."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("publish_rest", ROOT / "deploy/apim/publish_rest.py")
publisher = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publisher)
TENANT = "10000000-0000-4000-8000-000000000001"
ALLOW = [{"action": "Allow", "ipAddressRange": "10.0.1.0/27"}]
ORIGIN = "https://test.internal.example.azurecontainerapps.io"


def test_entra_policy_guards_every_route_except_ui_and_health():
    inbound = ET.fromstring(publisher.render_policy(TENANT, "api://fusion", ORIGIN)).find("inbound")
    public = inbound.find("set-variable").get("value")
    assert 'Request.Method == "GET"' in public
    assert '"/ontology-fusion/v1/healthz"' in public and '"/ontology-fusion/v1"' in public
    protected = inbound.find("choose/when")
    assert '!(bool)context.Variables["fusionPublic"]' in protected.get("condition")
    jwt = protected.find("validate-azure-ad-token")
    assert jwt.get("header-name") == "Authorization" and jwt.get("tenant-id") == TENANT
    assert jwt.findtext("audiences/audience") == "api://fusion"
    assert jwt.findtext("required-claims/claim[@name='iss']/value") == f"https://login.microsoftonline.com/{TENANT}/v2.0"
    assert jwt.findtext("required-claims/claim[@name='tid']/value") == TENANT
    assert inbound.find("set-backend-service").get("base-url") == ORIGIN
    assert "fusionCallerAuthorization" in inbound.findtext("choose/when/set-header[@name='Authorization']/value")
    limits = inbound.find("set-variable[@name='fusionBodyStatus']").get("value")
    assert "26214400" in limits and "16777216" in limits and "Transfer-Encoding" in limits
    assert list(inbound).index(inbound.find("set-variable[@name='fusionBodyStatus']")) < list(inbound).index(inbound.find("base"))


@pytest.mark.parametrize("environment, ingress", [
    ({"publicNetworkAccess": "Enabled"}, {"external": True}),
    ({"publicNetworkAccess": "Disabled"}, {"external": True, "allowInsecure": True}),
    ({"vnetConfiguration": {"internal": True}}, {"external": False}),
])
def test_backend_must_be_private_and_https(environment, ingress):
    with pytest.raises(ValueError):
        publisher.private_origin({"ingress": {"fqdn": ORIGIN[8:], **ingress}}, environment, ["10.0.1.0/27"])


@pytest.mark.parametrize("omit_route", [False, True])
def test_publish_verifies_route_set_before_enabling_backend(tmp_path, monkeypatch, omit_route):
    contract = {"openapi": "3.1.0", "paths": {"/healthz": {"get": {}}, "/chat": {"post": {}}}}
    (tmp_path / "openapi.json").write_text(json.dumps(contract))
    (tmp_path / "rest-policy.xml").write_text((publisher.HERE / "rest-policy.xml").read_text())
    monkeypatch.setattr(publisher, "HERE", tmp_path)
    events = []
    imported = [{"method": "GET", "urlTemplate": "/healthz", "name": "health"},
                {"method": "GET", "urlTemplate": "/obsolete", "name": "old"}]
    if not omit_route:
        imported.append({"method": "POST", "urlTemplate": "/chat", "name": "chat"})

    def fake_az(*args):
        if args[:2] == ("containerapp", "show"):
            return {"env": "/private/env", "ingress": {"external": True, "fqdn": ORIGIN[8:], "ipSecurityRestrictions": ALLOW}}
        if args[:2] == ("rest", "--method"):
            if args[2] == "put":
                doc = json.loads(Path(args[args.index("--body") + 1][1:]).read_text())
                closed = doc["properties"]["value"] == publisher.CLOSED
                assert ("If-Match=*" in args) is not closed
                events.append("close" if closed else "enable")
                return
            if "/policies?" in args[args.index("--url") + 1]:
                return []
            return {"vnetConfiguration": {"internal": True}}
        if args[:3] == ("apim", "api", "list"):
            return []
        if args[:3] in (("apim", "api", "create"), ("apim", "api", "import")):
            assert args[args.index("--service-url") + 1] == publisher.SINK
            events.append(args[2])
            return
        if args[:4] == ("apim", "api", "operation", "list"):
            return imported
        if args[:4] == ("apim", "api", "operation", "delete"):
            assert args[args.index("--operation-id") + 1] == "old"
            events.append("remove-stale")
            return
        raise AssertionError(args)

    monkeypatch.setattr(publisher, "az", fake_az)
    args = SimpleNamespace(subscription=TENANT, resource_group="rg", service="service",
                           container_app_id="/app", tenant_id=TENANT, audience="fusion", allowed_origin_cidr=["10.0.1.0/27"])
    if omit_route:
        with pytest.raises(ValueError, match="Missing routes"):
            publisher.publish(args)
        assert events == ["create", "close", "import", "remove-stale"]
    else:
        publisher.publish(args)
        assert events == ["create", "close", "import", "remove-stale", "enable"]


def test_private_backend_rejects_unrestricted_ingress_and_extra_sources():
    ingress = {"external": True, "fqdn": ORIGIN[8:]}
    env = {"publicNetworkAccess": "Disabled"}
    with pytest.raises(ValueError, match="Allow ingress rules"):
        publisher.private_origin({"ingress": ingress}, env, ["10.0.1.0/27"])
    ingress["ipSecurityRestrictions"] = ALLOW
    with pytest.raises(ValueError, match="outside the approved"):
        publisher.private_origin({"ingress": ingress}, env, ["10.0.1.2/32"])
    assert publisher.private_origin({"ingress": ingress}, env, ["10.0.1.0/27"]) == ORIGIN


def test_checked_in_openapi_matches_public_route_policy():
    contract = json.loads((publisher.HERE / "openapi.json").read_text())
    routes = publisher.operations(contract)
    assert {("GET", "/"), ("GET", "/healthz")} <= routes
    for verb, path in routes:
        security = contract["paths"][path][verb.lower()].get("security", contract.get("security"))
        assert bool(security) == ((verb, path) not in {("GET", "/"), ("GET", "/healthz")})
