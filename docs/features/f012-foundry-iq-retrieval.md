# F012 — Foundry IQ retrieval

Retrieve cited passages from an existing Foundry IQ knowledge base as an optional chat source.

1. Configure the Azure AI Search endpoint and the mapping from application knowledge base to remote knowledge base. The serving runtime needs both its service credential and a request-scoped user credential for permission-aware retrieval. [Configuration](../../.env.example)
2. Send a scoped `POST /chat` request with `include_foundry_iq` set to `true`. Use a question appropriate for that user's permitted sources. Inspect `sources` for `foundry_iq` and its status.
3. For an available result, compare each returned Foundry IQ citation and locator with an accessible reference. The adapter uses extractive retrieval and requires a retained reference for each chunk it accepts. Historical query dates apply to canonical facts. Foundry IQ citations are marked as current external evidence. [Chat workflow](f009-chatbot-and-source-aware-retrieval.md)

**Validation.** Adapter and runtime tests exercise reference mapping, service credentials, caller scoping and denial. Test the deployed source with readers of differing permissions to establish actual permission trimming. The gateway quality runner evaluates canonical-source answers with IQ disabled. Record Foundry IQ acceptance separately. [Adapter tests](../../tests/test_foundry_iq.py) · [Runtime tests](../../tests/test_runtime_features.py)
