# 15 — OpenTelemetry and Azure Monitor

## Mechanism

A trace connects operations within one submission or chat request. Spans identify stages such as artifact storage, document analysis, model inference, validation, commit, and projection. Metrics summarize rates and durations. Logs explain selected events. They complement the business audit trail; they do not replace canonical fact history.

For new Python applications, current Microsoft guidance recommends `microsoft-opentelemetry` with `use_microsoft_opentelemetry(...)`. Azure Monitor export reads the configured Application Insights connection string. Existing applications using the Azure Monitor distribution do not need to initialize both; duplicate initialization can duplicate telemetry or create confusing provider behavior.

Useful dimensions include stage, outcome, provider, schema digest, model/deployment identifier, attempt count, and correlation ID. Avoid raw document text, full prompts, retrieved emails, bearer tokens, and secrets. High-cardinality customer values make poor metric labels and can disclose sensitive data.

## Why OpenTelemetry; the alternative

OpenTelemetry provides common instrumentation concepts while exporting to the existing Microsoft monitoring stack. Handwritten log lines are simpler initially but become difficult to correlate across queue deliveries and HTTP dependencies. Full content capture may aid debugging but creates retention and access burdens; use targeted, explicitly authorized diagnostics instead.

## Read the code

Find the telemetry initialization module and stage wrappers. Confirm startup initializes once, optional telemetry failure does not silently corrupt work, and errors are classified without logging credentials. Check whether the delivered implementation emits full spans or only structured events; the capability matrix must describe the actual level.

## Fifteen-minute exercise

Run `python -m pytest -q tests/test_telemetry.py`. The in-memory exporter exercises an outbox dispatch, a failed queue poll and a denied MCP read. Inspect the fixed span names, status and error class. The tests also exercise the live entry points without contacting Azure. In the live lab, perform an authorized operation and locate its records in your Application Insights workspace. [Trace an operation](../../docs/OPERATIONS.md#trace-a-submission-across-azure-services)

## Operational questions

Can you see a growing outbox backlog? Are retries rising for one provider? Are schema-validation failures increasing after a release? Can you tell an unavailable source from an empty successful result? These questions are more useful than a dashboard that only reports HTTP 200 rates.

## Primary references

- [Enable Microsoft OpenTelemetry](https://learn.microsoft.com/en-us/azure/azure-monitor/app/opentelemetry-enable?tabs=python)
- [Python distribution reference](https://learn.microsoft.com/en-us/python/api/opentelemetry-python/opentelemetry-overview)
- [OpenTelemetry concepts](https://opentelemetry.io/docs/concepts/)


## Verify the Azure database signal

For the HorizonDB deployment, route server logs through the cluster's diagnostic settings to your Log Analytics workspace. Send a synthetic event and verify its resource ID and time in `HorizonDBServerLogs`. Look up the matching application operation in Application Insights and the approval decision in the application's review record. Record the three references in the tenant acceptance report. [HorizonDB checks](../../docs/HORIZONDB_MIGRATION.md#verify-ongoing-recovery-and-operations) · [Microsoft logging guide](https://learn.microsoft.com/en-us/azure/horizondb/monitor/how-to-configure-and-access-logs)
