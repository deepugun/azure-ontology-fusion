"""Export the application contract for APIM import without configuring a tenant."""
import argparse
import json
from pathlib import Path
from types import SimpleNamespace

from ontology_fusion.api import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the checked-in contract is stale")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "deploy/apim/openapi.json"
    # Building the schema only registers handlers. No credentials, model, or stores are needed.
    schema = create_app(SimpleNamespace(local=True)).openapi()
    operations = [op for methods in schema["paths"].values() for op in methods.values()]
    if len({op["operationId"] for op in operations}) != len(operations):
        parser.exit(1, "Each REST operation needs a unique operationId\n")
    rendered = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.check:
        if not path.exists() or path.read_text(encoding="utf-8") != rendered:
            parser.exit(1, "Regenerate the gateway contract with python scripts/export_openapi.py\n")
    else:
        path.write_text(rendered, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
