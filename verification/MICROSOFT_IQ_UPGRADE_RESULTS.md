# Microsoft IQ upgrade verification — November 21, 2026

- `python -m compileall -q src/ontology_fusion`: **PASS**.
- `python -m pytest tests/test_foundry_iq.py -q`: **PASS**, 6 tests.
- `python -m pytest -q tests/test_foundry_iq.py tests/test_discovery.py`: **PASS**, 14 tests and 4 subtests.
- `python -m pytest -q --ignore=tests/test_mcp.py`: **INCOMPLETE**, 106 passed, 24 failed due to missing optional dependencies (`pyshacl`, `azure`, `microsoft`), 11 subtests passed.
- `python -m pytest -q`: **BLOCKED** at test collection (`ModuleNotFoundError: mcp`); no full regression claim.
- `python -m ruff check ...`: **BLOCKED** (`No module named ruff`).
- Azure Foundry IQ, Fabric ontology MCP, Retriever 1 and knowledge-graph live tests: **NOT RUN**; tenant endpoints and permission context unavailable.

The new adapter uses the published REST contract and mocks; it is not evidence of successful production integration.
