"""Regression contracts for the MCP gateway policies and the pinned SDK's public routes."""
from pathlib import Path
import xml.etree.ElementTree as ET

from mcp.server.auth.routes import build_resource_metadata_url
from pydantic import AnyHttpUrl


ROOT = Path(__file__).resolve().parents[1] / "deploy" / "apim"


def test_mcp_authentication_and_discovery_match_the_server():
    policy = ET.parse(ROOT / "mcp-transport-policy.xml")
    validator = policy.find("./inbound/validate-jwt")
    assert validator is not None
    assert validator.attrib["header-name"] == "Authorization"
    assert validator.attrib["require-scheme"] == "Bearer"
    assert validator.attrib["require-signed-tokens"] == validator.attrib["require-expiration-time"] == "true"
    assert validator.findtext("./issuers/issuer") == "https://login.microsoftonline.com/{{fusion-mcp-tenant}}/v2.0"
    assert validator.findtext("./audiences/audience") == "{{fusion-mcp-audience}}"
    challenge = policy.find("./on-error/choose/when")
    assert validator.attrib["id"] in challenge.attrib["condition"]
    assert challenge.find("return-response/set-status").attrib["code"] == "401"
    assert challenge.findtext("return-response/set-header[@name='WWW-Authenticate']/value") == (
        'Bearer resource_metadata="{{fusion-mcp-discovery}}"'
    )
    discovery = ET.parse(ROOT / "mcp-discovery-policy.xml")
    assert discovery.find(".//validate-jwt") is None
    for route in (policy, discovery):
        assert route.find("inbound/set-backend-service").attrib["backend-id"] == "ontology-fusion-mcp-backend"
    assert discovery.find("inbound/set-header[@name='Authorization']").attrib["exists-action"] == "delete"
    backend_path = discovery.find("inbound/rewrite-uri").attrib["template"]
    resource_url = AnyHttpUrl("https://api.example.org/ontology-fusion/mcp")
    assert build_resource_metadata_url(resource_url).path == backend_path


def test_mcp_preserves_identity_streams_and_transport_headers():
    policy = ET.parse(ROOT / "mcp-transport-policy.xml")
    inbound = list(policy.find("inbound"))
    assert inbound[0].tag == "set-variable" and '"Authorization"' in inbound[0].attrib["value"]
    assert [node.tag for node in inbound[1:4]] == ["base", "set-header", "validate-jwt"]
    assert inbound[2].attrib["name"] == "Authorization"
    assert inbound[0].attrib["name"] in inbound[2].findtext("value")
    assert policy.find("inbound/rewrite-uri").attrib["template"] == "/mcp"
    assert policy.find("backend/forward-request").attrib == {
        "buffer-request-body": "false", "buffer-response": "false", "fail-on-error-status-code": "false"
    }
    modified_headers = {node.attrib["name"].lower() for node in policy.iter("set-header")}
    assert {"mcp-session-id", "mcp-protocol-version", "last-event-id", "accept", "content-type", "origin"}.isdisjoint(modified_headers)
    assert policy.find(".//authentication-managed-identity") is None
    assert policy.find(".//retry") is None


def test_template_exposes_only_mcp_transport_verbs_and_public_metadata_get():
    template = (ROOT / "mcp.bicep").read_text()
    assert "var transportPath = 'ontology-fusion/mcp'" in template
    assert "var discoveryPath = '.well-known/oauth-protected-resource/${transportPath}'" in template
    assert "[for verb in ['POST', 'GET', 'DELETE']:" in template
    assert "name: 'get-resource-metadata'" in template and "method: 'GET'" in template
    assert template.count("urlTemplate: '/'") == 2
    assert template.count("subscriptionRequired: false") == 2
    assert "dependsOn: [transportPolicy]" in template
    assert "dependsOn: [discoveryPolicy]" in template
