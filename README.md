# ReceiptBoundary

**English** | [简体中文](README.zh-CN.md)

Offline reconciliation of agent output claims against separately exported, recorded effect receipts.

A tool can report an error after an export has already committed. A successful
tool response can also arrive before any independent evidence of the output.
ReceiptBoundary keeps these facts separate, including what evidence was present at
a claim's collector-sequence boundary and what appeared by the end of the bundle.

It is not an agent runtime, retry manager, source of truth, or signature verifier.
No network, models, instruments, or runtime dependencies.

## Quick start

Python 3.10+. From a local checkout:

```bash
python -m pip install .
receiptboundary --agent examples/agent.jsonl --receipts examples/receipts.jsonl
receiptboundary --agent examples/agent-early.jsonl --receipts examples/early-receipts.jsonl --format json
receiptboundary --agent examples/agent.jsonl --receipts examples/no-receipts.jsonl
```

All examples are synthetic. The first exits 1 (late evidence), the second exits 0,
and the third exits 1 (no matching receipt). The first prints:

```text
ReceiptBoundary v1 | outputs=1 | unmatched receipts=0
"demo-1" / "export-7" / "result.csv"
  tool 2: tool_error
  claim 3: at claim=not confirmed (no matching effect); by end=supported
  intent by end=supported
FINDINGS
```

An error does not erase a receipt; a receipt does not erase an error. A late receipt
does not retrospectively support the claim at sequence 3. An unmatched output is
not proof that nothing happened.

## Input contract, version 1

Two UTF-8 JSONL files, one trusted collector sequence shared across both. Every
nonblank line is an object; sequence values are positive, globally unique integers,
strictly increasing within each file. A collector must assign sequences based on
record arrival or the visibility boundary it actually captures, not sort by
producer timestamps. Producer timestamps alone cannot establish claim-time evidence.

Every event requires these exact shared fields:

| Field | Type | Meaning |
|---|---|---|
| `seq` | integer | trusted collector order |
| `kind` | string | event type below |
| `run_id` | identifier | particular execution, not a reused replay label |
| `operation_id` | identifier | logical operation across retries |
| `output_id` | identifier | one expected once-only output of that operation |

Additional required fields by event type:

| File | Kind | Fields |
|---|---|---|
| Agent | `intent` | `digest` |
| Agent | `tool_outcome` | `attempt_id`, `outcome` |
| Agent | `claim` | `digest` |
| Receipt | `effect` | `effect_id`, `digest` |

Identifiers are nonempty exact strings (no padding or control characters).
Digests use `sha256:` plus 64 lowercase hex digits and refer to an immutable
expected payload/version, not a mutable filename. The exporter calculates them;
this tool does not open the payload. One intent per (run, operation, output);
claims and tool outcomes require a preceding intent. A receipt before its
intent is an anomaly. Unmatched receipts are reported, not reassigned.
The receipt file is explicitly supplied separately from the agent file.
Effect IDs must be stable and unique across that provider export for distinct
logical effects, including across runs. A redelivery uses the same effect ID.

Allowed tool outcomes: `transport_ack`, `api_completed`, `tool_result`,
`tool_error`, `timeout`, `unavailable`, `action_succeeded`, `action_failed`.
These are reported statuses, not proof of the effect. Record external
protocol events in this normalized form before auditing; adapters are not included.

## Reconciliation and output

At each claim and at the end, the report checks exact run, operation, output
and digest identity; one matching distinct effect ID; no conflicting reuse
of that ID, pre-intent receipts, or additional reported effects for the output.
Repeated delivery of the same ID and same identity/digest is not a second effect.
Conflicts discovered late affect the end snapshot, not earlier snapshots.
The intended payload digest must equal the claim digest.
The JSON report includes file SHA-256s, physical line and collector sequence
references, tool outcomes, unmatched receipts and both claim snapshots.
No claim is synthesized when the intent has none.

Exit codes: 0 = no reconciliation findings in supplied records;
1 = reconciliation findings (including unsupported claims, unintended receipts,
or unconfirmed intended outputs); 2 = invalid/unreadable input, with stderr
and no report. A reported tool error alone is not a reconciliation finding.

**Limits:** exactly one immutable expected effect per logical output.
This is an offline consistency check for a trusted, already-normalized bundle.
It cannot authenticate receipt authorship, prove the collector reached the model,
detect omitted events, establish physical execution, validate the actual payload,
guarantee exactly-once execution, or determine whether retrying is safe.
Different provider namespaces must be normalized to globally unique effect IDs.
It loads the bundle in memory; it is intended for modest per-run exports rather
than large-scale telemetry streaming. A valid receipt remains a report from
its supplied source, not proof of real-world state.

## Why this matters

The [MCP Tasks specification (2026-07-28)](https://github.com/modelcontextprotocol/ext-tasks/blob/main/specification/2026-07-28/tasks.md#task-execution-errors)
distinguishes a completed task containing a tool error from an underlying RPC
failure. ReceiptBoundary does not interpret either status as independent effect
evidence. The motivating example above is synthetic, not a claim that MCP
commits outputs before errors. The same separation can be useful for laboratory
software exports and simulation artifacts. No hardware control or MCP/ROS
integration is included.

## Development

```bash
python -m pip install .
python -m unittest discover -s tests -v
```

MIT-licensed. Developed with AI assistance; tests and examples are synthetic.
