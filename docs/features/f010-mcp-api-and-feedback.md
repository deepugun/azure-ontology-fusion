# F010 — MCP API and feedback

MCP clients can read the same ontology and facts as REST clients, ask cited questions and submit feedback on their own answers.

1. Connect to the gateway’s `/ontology-fusion/mcp` endpoint using Streamable HTTP. An unauthenticated request returns a bearer challenge with a public resource metadata URL. Use the configured Entra authorization flow, then initialize the MCP session and list its tools. [Gateway and discovery](../APIM_MCP.md)
2. Call `get_ontology`, `query_facts` or `ask_knowledge` with an authorized knowledge base and the required scope. A configured PostgreSQL runtime adds `graph_snapshot` and `graph_neighbors`. Compare the returned ontology digest with the REST response.
3. Submit feedback through MCP `submit_feedback` or REST `POST /feedback`. Supply the answer ID, knowledge base, submission, category, comment and command ID. Reuse the same payload and command ID to retry. Inspect the feedback ID, queue and status.
4. A `Fact.Approver` can read `GET /knowledge/{kb}/submissions/{id}/feedback/{feedback_id}` to inspect resolution. A fact correction requires a separate evidence-backed candidate and approval. [Fact review](f006-canonical-bitemporal-facts.md)

**Validation.** Protocol and feedback tests cover tool calls, answer ownership, idempotency and resolution. Exercise discovery through the deployed gateway with the configured public resource URL before accepting the live transport. [MCP tests](../../tests/test_mcp.py) · [Feedback tests](../../tests/test_feedback_resolution.py)
