"""Publish the repository's HTTP OpenAPI contract to an existing public-cloud Azure APIM instance."""
import argparse
import json
from ipaddress import ip_network
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import UUID
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
API_ID = "ontology-fusion-rest-v1"
BACKEND_ID = "ontology-fusion-rest-v1-backend"
SUFFIX = "ontology-fusion/v1"
# Only the final authenticated policy points to a reachable backend.
SINK = "https://ontology-fusion-unpublished.invalid"
VERSION = "2024-05-01"
METHODS = {"get", "put", "post", "patch", "delete", "head", "options", "trace"}
CLOSED = """<policies><inbound><return-response><set-status code="503" reason="Publishing API" /></return-response></inbound>
<backend><base /></backend><outbound><base /></outbound><on-error><base /></on-error></policies>"""


def az(*args):
    result = subprocess.run(["az", *args, "--only-show-errors", "-o", "json"], check=True,
                            stdout=subprocess.PIPE, text=True)
    return json.loads(result.stdout) if result.stdout.strip() else None


def operations(contract):
    result = {(method.upper(), path) for path, item in contract["paths"].items()
              for method in item if method in METHODS}
    if not result or contract.get("openapi", "").split(".")[0] != "3":
        raise ValueError("Expected a checked-in OpenAPI 3 document with HTTP operations")
    return result


def private_origin(app, environment, approved_cidrs):
    ingress = app["ingress"]
    if not ingress or ingress.get("allowInsecure") or not ingress.get("external"):
        raise ValueError("Use HTTPS Container App ingress reachable from the APIM network")
    private = environment.get("vnetConfiguration") or {}
    if private.get("internal") is not True and environment.get("publicNetworkAccess") != "Disabled":
        raise ValueError("Place the backend behind an internal Container Apps environment or a private endpoint with public access disabled")
    approved = [ip_network(cidr) for cidr in approved_cidrs]
    if not approved or any(network.prefixlen == 0 for network in approved):
        raise ValueError("Specify the approved APIM and operations source CIDRs")
    rules = ingress.get("ipSecurityRestrictions") or []
    if not rules or any(rule.get("action") != "Allow" for rule in rules):
        raise ValueError("Configure explicit Container App Allow ingress rules for the gateway and approved operators")
    for rule in rules:
        source = ip_network(rule["ipAddressRange"])
        if not any(source.version == network.version and source.subnet_of(network) for network in approved):
            raise ValueError("Container App ingress allows traffic outside the approved source CIDRs")
    fqdn = ingress.get("fqdn", "")
    if not re.fullmatch(r"[a-z0-9.-]+\.azurecontainerapps\.io", fqdn):
        raise ValueError("Expected a Container Apps application FQDN in Azure public cloud")
    return "https://" + fqdn


def render_policy(tenant, audience):
    tenant = str(UUID(tenant))
    if not re.fullmatch(r"[A-Za-z0-9:/._-]+", audience):
        raise ValueError("Expected an Entra application ID or application ID URI for the audience")
    return (HERE / "rest-policy.xml").read_text().replace("TENANT_ID", tenant).replace(
        "API_AUDIENCE", escape(audience)).replace("BACKEND_ID", BACKEND_ID)


def publish(args):
    contract_file = HERE / "openapi.json"
    expected = operations(json.loads(contract_file.read_text()))
    group = ["-g", args.resource_group, "--service-name", args.service, "--subscription", str(UUID(args.subscription))]
    api_args = [*group, "--api-id", API_ID]
    service_url = (f"https://management.azure.com/subscriptions/{args.subscription}/resourceGroups/{args.resource_group}"
                   f"/providers/Microsoft.ApiManagement/service/{args.service}")
    root = f"{service_url}/apis/{API_ID}"
    app = az("containerapp", "show", "--ids", args.container_app_id, "--query",
             "{ingress:properties.configuration.ingress,env:properties.environmentId || properties.managedEnvironmentId}")
    env = az("rest", "--method", "get", "--url",
             f"https://management.azure.com{app['env']}?api-version=2024-03-01", "--query",
             "{vnetConfiguration:properties.vnetConfiguration,publicNetworkAccess:properties.publicNetworkAccess}")
    origin = private_origin(app, env, args.allowed_origin_cidr)
    policy = render_policy(args.tenant_id, args.audience)
    owner = f"{API_ID} publisher for {args.container_app_id.lower()}"
    backend_url = f"{service_url}/backends/{BACKEND_ID}?api-version={VERSION}"
    matches = az("rest", "--method", "get", "--url",
                 f"{service_url}/backends?api-version={VERSION}&$filter=name%20eq%20%27{BACKEND_ID}%27",
                 "--query", "value[].{name:name,owner:properties.description}")
    if matches and matches != [{"name": BACKEND_ID, "owner": owner}]:
        raise ValueError("Existing APIM backend is not owned by this publisher for the selected Container App")

    def list_ops():
        return az("apim", "api", "operation", "list", *api_args)

    def no_overrides(items):
        for item in items:
            policies = az("rest", "--method", "get", "--url",
                          f"{root}/operations/{item['name']}/policies?api-version={VERSION}", "--query", "value[].name")
            if policies:
                raise ValueError(f"Operation {item['name']} has its own policy. Resolve its inheritance before publication.")

    resources = az("apim", "api", "list", *group, "--query", "[].{name:name,path:path,backend:serviceUrl}")
    existing = next((item for item in resources if item["name"] == API_ID), None)
    if any(item["path"] == SUFFIX and item["name"] != API_ID for item in resources):
        raise ValueError("The requested API suffix already belongs to another API or revision")
    if existing:
        if existing["path"] != SUFFIX or (existing["backend"] or "").rstrip("/") != SINK:
            raise ValueError("Existing API has a different path or backend. Choose a dedicated API.")
        no_overrides(list_ops())
    else:
        az("apim", "api", "create", *api_args, "--path", SUFFIX, "--display-name", "Ontology Fusion REST v1",
           "--protocols", "https", "--subscription-required", "false", "--service-url", SINK)

    with TemporaryDirectory() as temp:
        policy_url = f"{root}/policies/policy?api-version={VERSION}"
        has_policy = az("rest", "--method", "get", "--url", f"{root}/policies?api-version={VERSION}", "--query", "value[].name")

        def write_policy(xml, update):
            path = Path(temp) / "policy.json"
            path.write_text(json.dumps({"properties": {"format": "rawxml", "value": xml}}))
            headers = ["--headers", "If-Match=*"] if update else []
            az("rest", "--method", "put", "--url", policy_url, *headers, "--body", "@" + str(path))

        write_policy(CLOSED, bool(has_policy))
        az("apim", "api", "import", *api_args, "--path", SUFFIX, "--display-name", "Ontology Fusion REST v1",
           "--specification-format", "OpenApiJson", "--specification-path", str(contract_file),
           "--protocols", "https", "--subscription-required", "false", "--service-url", SINK)
        seen = set()
        imported = list_ops()
        no_overrides(imported)
        for item in imported:
            route = (item["method"].upper(), item["urlTemplate"].split("?", 1)[0] or "/")
            if route not in expected:
                az("apim", "api", "operation", "delete", *api_args, "--operation-id", item["name"], "--if-match", "*")
            elif route in seen:
                raise ValueError(f"Duplicate imported route {route}")
            else:
                seen.add(route)
        if seen != expected:
            raise ValueError(f"APIM did not import all operations. Missing routes: {sorted(expected - seen)}")
        backend = {"protocol": "http", "url": origin, "description": owner,
                   "tls": {"validateCertificateChain": True, "validateCertificateName": True}}
        body = Path(temp) / "backend.json"
        body.write_text(json.dumps({"properties": backend}))
        az("rest", "--method", "put", "--url", backend_url, "--headers",
           "If-Match=*" if matches else "If-None-Match=*", "--body", "@" + str(body))
        actual = az("rest", "--method", "get", "--url", backend_url, "--query", "properties")
        if (actual.get("protocol") != "http" or actual.get("url", "").rstrip("/") != origin
                or actual.get("tls") != backend["tls"] or actual.get("description") != owner
                or any((actual.get("credentials") or {}).values()) or actual.get("proxy")):
            raise ValueError("APIM backend verification failed. REST API remains closed.")
        write_policy(policy, True)
    print(f"Published {len(seen)} operations at /{SUFFIX}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("subscription", "resource-group", "service", "container-app-id", "tenant-id", "audience"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--allowed-origin-cidr", action="append", required=True,
                        help="Approved APIM or operations source subnet/address. Repeat for each authorized range.")
    try:
        publish(parser.parse_args())
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
