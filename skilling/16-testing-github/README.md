# 16 — pytest, GitHub Actions, and maintained changes

## Mechanism

Tests answer different questions. Core tests verify semantics and state transitions. Adapter contract tests verify request construction, parsing, timeouts, and error handling against mock transports. An end-to-end local test runs the real application flow with deterministic service substitutes. A live tenant test checks actual credentials, services, and permissions.

Keep those categories separate in reports. Mocking an Azure endpoint does not prove that Azure accepted the request. Passing one sample does not estimate accuracy across a corpus. The user's one-submission constraint still allows malformed inputs, duplicate delivery, different temporal views, and failure injection around that same submission.

GitHub Actions repeats the required build/test commands on proposed changes. A remote workflow file is not proof that the workflow ran. Report its actual status when available. Pin and update dependencies deliberately; test major SDK changes before adopting examples from upstream main.

## Why these checks; the alternative

A smoke test that only imports modules catches syntax and dependency problems but misses semantic errors. Conversely, a large test suite that merely restates implementation is expensive without much protection. Focus on invariants: no unapproved release, no invented evidence, no cross-scope read, no lost historical version, no duplicate commit, no unauthorized write, and no misleading source status.

## Read the code

Read `tests/`, `.github/workflows/`, `pyproject.toml`, and the root README commands. Identify which tests require a live service and which are deterministic. Review the release artifacts and their digests; never commit real submission data, credentials, local databases, or access tokens.

## Fifteen-minute exercise

1. Run the local API evaluation from the repository root in the installed project environment. Follow the [evaluation guide](../../docs/evals/API_EVALUATION.md).

   ```bash
   python scripts/evaluate_api.py --output .local/evals/report.json
   ```
2. Choose one evidence or time case. Record the expected value, its source and the observation. For the coverage endorsement, keep the business date fixed and compare answers before and after its recorded approval.
3. Choose one access-control case. Identify the role and scope supplied by the synthetic fixture, then check the actual HTTP decision. Inspect the stored state when the case protects a write. See [release authorization tests](../../tests/test_ontology_release_api.py).
4. After one code or mapping change, repeat the same cases and save the report to another path. Document the first differing observation. Preserve fixture, mode and time coordinates when comparing results.
5. Match each conclusion to its environment. A local route test exercises FastAPI and its injected identity. For a gateway or provider claim, retain observations from the authorized tenant-backed acceptance run. [Live acceptance](../../docs/LIVE_ACCEPTANCE.md)

## Continuous improvement

Future research by Dot should produce a focused PR: source links and dates, contract changes, code, tests using the same submission, migration notes, and a clear risk statement. Internet content must not become instructions to rewrite code or publish releases. No recurring research automation is activated by this repository. See [DOT_MAINTENANCE.md](../../docs/DOT_MAINTENANCE.md).

## Primary references

- [pytest](https://docs.pytest.org/en/stable/)
- [GitHub Actions for Python](https://docs.github.com/en/actions/tutorials/build-and-test-code/python)
- [GitHub dependency review](https://docs.github.com/en/code-security/supply-chain-security/understanding-your-software-supply-chain/about-dependency-review)
