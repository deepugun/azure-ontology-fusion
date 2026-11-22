"""Export the application contract for APIM import without configuring a tenant."""
import argparse
import json
from pathlib import Path
import re
from types import SimpleNamespace

from ontology_fusion.api import create_app


HTTP_METHODS = {"get", "put", "post", "delete", "patch", "options", "head", "trace"}


def routes(schema):
    return {(method, path): operation for path, item in schema["paths"].items()
            for method, operation in item.items() if method in HTTP_METHODS}


def gateway_id_errors(schema):
    # APIM normalizes names and appends an order-dependent suffix to resolve collisions.
    seen = {}
    errors = []
    for (method, path), op in routes(schema).items():
        label = f"{method.upper()} {path}"
        name = re.sub(r"[^a-z0-9]+", "-", op.get("operationId", "").lower()).strip("-")[:76]
        if not name:
            errors.append(f"{label} has no usable APIM operation ID")
        elif name in seen:
            errors.append(f"{label} and {seen[name]} share APIM operation ID {name}")
        seen[name] = label
    return errors


def compatibility_errors(accepted, current):
    """Check published operation identities, auth metadata and wire representations."""
    errors = []
    new_routes = routes(current)
    for (method, path), old in routes(accepted).items():
        label = f"{method.upper()} {path}"
        new = new_routes.get((method, path))
        if new is None:
            errors.append(f"{label} was removed")
            continue
        if old["operationId"] != new["operationId"]:
            errors.append(f"{label} changed operationId {old['operationId']} to {new['operationId']}")
        if old.get("security", accepted.get("security", [])) != new.get("security", current.get("security", [])):
            errors.append(f"{label} changed its security requirements")
        old_body, new_body = old.get("requestBody", {}), new.get("requestBody", {})
        if new_body.get("required") and not old_body.get("required"):
            errors.append(f"{label} now requires a request body")
        for media in sorted(old_body.get("content", {}).keys() - new_body.get("content", {}).keys()):
            errors.append(f"{label} dropped request media type {media}")
        for status, response in old["responses"].items():
            if not status.startswith("2"):
                continue
            new_response = new["responses"].get(status)
            if new_response is None:
                errors.append(f"{label} dropped HTTP {status}")
                continue
            for media in sorted(response.get("content", {}).keys() - new_response.get("content", {}).keys()):
                errors.append(f"{label} dropped HTTP {status} media type {media}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the checked-in contract is stale")
    parser.add_argument("--against", type=Path, metavar="OPENAPI_JSON",
                        help="Check existing operation identities, access and media against an accepted contract")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "deploy/apim/openapi.json"
    # Building the schema only registers handlers. No credentials, model, or stores are needed.
    schema = create_app(SimpleNamespace(local=True)).openapi()
    errors = gateway_id_errors(schema)
    if args.against:
        try:
            baseline = json.loads(args.against.read_text(encoding="utf-8"))
            errors.extend(compatibility_errors(baseline, schema))
        except (OSError, ValueError, KeyError) as exc:
            parser.exit(1, f"Cannot read accepted OpenAPI contract: {exc}\n")
    if errors:
        parser.exit(1, "\n".join(errors) + "\n")
    rendered = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.check:
        if not path.exists() or path.read_text(encoding="utf-8") != rendered:
            parser.exit(1, "Regenerate the gateway contract with python scripts/export_openapi.py\n")
    else:
        path.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
