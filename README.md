# ReceiptBoundary

**English** | [简体中文](README.zh-CN.md)

Offline reconciliation of agent output claims against separately exported, recorded effect receipts.

A tool can report an error after an export has already committed. A successful
tool response can also arrive before any independent evidence of the output.
ReceiptBoundary keeps these facts separate, including what evidence was present at
a claim's collector-sequence boundary and what appeared by the end of the bundle.

It is not an agent runtime, retry manager, source of truth, or signature verifier.
No network, models, instruments, or runtime dependencies.

## Replay Studio · 0.7

**The export timed out. Did it write twice?** Compare the agent's story with what the store actually recorded. No model key, database or external service. Python 3.10+ from a checkout:

```bash
python -m pip install .
receiptboundary-studio
```

Open the private loopback URL printed in your terminal. Start on **results.csv → Compare runs**. The second step changes from a completed call to a timeout. In **Replay**, select claim #12: no receipt was visible yet. #13 and #14 then identify separate copies, not just a second delivery of the same receipt. **Audit evidence** shows source lines, payload digests and snapshots.

| Demo output | What to investigate |
| --- | --- |
| index.json | Normal control: one receipt before the claim. |
| summary.csv | Claim #7 precedes receipt #8. Evidence arrived late. |
| results.csv | Lost response after write, then retry. Same bytes, two IDs. |
| report.txt | A file blocks directory creation. A claim follows the error without a receipt. |

**Import logs** accepts a pair of UTF-8 JSONL files per run in the contract below, not arbitrary framework traces. Choose or drop a file into each field. The local process checks them in memory. Reload to reset to the demo. Stop with Ctrl+C. Never share the session URL or expose this desktop tool through a proxy. Exported JSON contains audit reports for both lanes, not a re-importable event stream.

### Keep evidence across process restarts

The in-memory collector disappears on exit. Use a local SQLite journal when an observer may finish after the original writer exits. This [example](examples/journal.py) writes a real file, simulates a lost response and reopens the journal before reading back the file. Start with fresh directory names.

```bash
python examples/journal.py journal-demo
receiptboundary-journal inspect journal-demo/capture.sqlite
receiptboundary-journal export journal-demo/capture.sqlite --output recovered
receiptboundary-studio --journal journal-demo/capture.sqlite
```

Open the printed local URL and click **Refresh journal**. The opening view is explicitly a demo. Each click reads a consistent committed prefix, not a live feed. The browser never selects a database path. A failed refresh does not replace the last view. Download any investigation notes before changing snapshots.

- Initialize once before starting producers: `receiptboundary-journal init run.sqlite --run-id run-1`. In each process use `from receiptboundary.journal import DurableCapture` and `capture = DurableCapture("run.sqlite", "run-1")`. It offers the same agent, observer, snapshot and export methods as the in-memory SDK.
- A commit assigns the collector sequence. This orders recorded events, **not** external writes. An uncertain database commit is not a signal to blindly retry. If a crash left a hot rollback journal, reopen the trusted journal with its original run ID for recovery before read-only inspection.
- Only use trusted local files. Not encrypted, tamper-proof or intended for shared network filesystems. One run, up to 4,096 events and 16 MiB per stream. Keep the database and side files private. Export writes two files, not an atomic pair; discard interrupted exports. Journal commands return 0 on operation success, 2 on error, not an audit verdict.

### Investigate a lost commit response

Both clients see the same timeout followed by a successful retry. **Only one writes twice.** Run from the installed checkout in a fresh directory for outputs. The SQLite commits are real; the response loss is injected after commit. A separate connection reads the resulting rows. The protected writer enforces a unique operation key and rejects different bytes on a key collision.

```bash
python examples/sqlite_retry.py retry --operations 3
receiptboundary-case pack --agent retry/agent.jsonl --receipts retry/receipts.jsonl \
  --baseline-agent retry/baseline-agent.jsonl --baseline-receipts retry/baseline-receipts.jsonl \
  --output retry.rbcase.json
receiptboundary-case open retry.rbcase.json --output retry.html
receiptboundary-history --pair retry/agent.jsonl retry/receipts.jsonl \
  --pair retry/baseline-agent.jsonl retry/baseline-receipts.jsonl --format html > history.html
receiptboundary-sarif --agent retry/agent.jsonl --receipts retry/receipts.jsonl \
  --agent-uri retry/agent.jsonl --receipt-uri retry/receipts.jsonl > retry.sarif
```

Expect **6 rows vs 3**. Open `retry.html` and choose **Compare runs**: the extra receipt is the difference. Both `case open` and `sarif` intentionally exit 1 for current findings; use the commands individually. Case packing and history return 0 on success, not a clean verdict. Invalid input returns 2. Shell redirection replaces existing files.

| Workflow | Interpretation |
| --- | --- |
| **Import logs → Portable case** | Rechecks byte lengths and SHA-256 before fresh audit. CLI pack also accepts `--otel`. A case contains full original bytes, including any sensitive trace attributes, not just the filtered view. No encryption or sender authentication. No artifact files, saved verdicts or notes. 16 MiB per member, 112 MiB envelope; Studio's 8 MiB request cap still applies. |
| **Bookmark event → Bookmarks** | Add private notes and jump back to evidence. Download before closing. Re-import checks both lanes' agent and receipt hashes plus event identity; not bound to telemetry or artifact files. JSON contains note text and IDs. Left/right step through replay; Esc pauses. |
| **OpenTelemetry → Call tree** | Inspect the nested demo in Studio. Overlapping direct child intervals count once. Missing parents and cycles are flagged. Cross-service or invalid intervals may have no coverage estimate. Bars reflect recorded times, not CPU time or a causal critical path. |
| **History** | Supply up to 64 ordered pairs (64 MiB total, 100k cells). Exact repeats count once; a reused run ID with changed inputs is rejected. **0** is observed without this finding; **—** is no coverage. One fault can affect several scopes. The report includes identifiers. |
| **SARIF 2.1.0** | Local reliability findings link to physical JSONL lines. Set repository-relative labels explicitly for tracked sources. No upload, no automatic source-code attribution. Review labels and counts before sharing. |

### Reproduce the incident on disk

```bash
receiptboundary-replay --demo --output demo.html
python examples/reproduce.py capture
receiptboundary-replay --agent capture/agent.jsonl --receipts capture/receipts.jsonl \
  --baseline-agent capture/baseline-agent.jsonl --baseline-receipts capture/baseline-receipts.jsonl \
  --output incident.html
```

Open either generated HTML directly; no server is needed for playback. Both replay commands intentionally exit **1**. Use new names each time. The agent, payloads and lost response are simulated. The writes and blocked directory error are real. A separate read path in the same process inspects the files; it is not an independent trust boundary. Inspect `capture/incident/results.csv/` for both copies.

### From instrumentation to CI

Run after the reproduction above. The first command is a separate [SDK example](examples/capture_export.py); the others use the incident in `capture/`. The trace import returns 0; replay, gate and share intentionally return 1 for this incident. Use fresh output names.

```bash
python examples/capture_export.py sdk-run
receiptboundary-otel --input examples/traces.json --agent capture/agent.jsonl --receipts capture/receipts.jsonl
receiptboundary-replay --agent capture/agent.jsonl --receipts capture/receipts.jsonl --otel examples/traces.json --output traced.html
receiptboundary-gate --agent capture/agent.jsonl --receipts capture/receipts.jsonl \
  --baseline-agent capture/baseline-agent.jsonl --baseline-receipts capture/baseline-receipts.jsonl --format json
receiptboundary-share --agent capture/agent.jsonl --receipts capture/receipts.jsonl --output incident.md
```

1. **Capture**: `receiptboundary.capture.Capture(run_id)` assigns a shared sequence to agent and observer records. Snapshot both streams with `snapshot()` or export to a fresh directory. Single process, in memory, thread-safe; not a durable journal. Observe the destination separately. A tool response is never a receipt.
2. **All events → Triage**: filter across outputs, then jump to a linked claim or receipt. One fault may affect both intent and claim: the demo has five findings across three outputs. Checks suggest investigation steps, not causes. Each finding retains up to 32 references.
3. **OpenTelemetry**: add an optional current [OTLP JSON](https://opentelemetry.io/docs/specs/otlp/) trace in Import logs or pass `--otel`. Accepts resourceSpans exports (one object or JSONL, hex IDs, numeric status, up to 4,096 spans / 16 MiB). Use string attributes `receiptboundary.run_id`, `receiptboundary.operation_id`, `receiptboundary.output_id`, `receiptboundary.attempt_id`. Only an exact unique match links to a tool. Trace timing does not set collector order or change the verdict. Service names and trace IDs can be sensitive. Demo spans are synthetic.
4. **Regression gate**: compare one run per side from v1 evidence. Exit 1 on increased finding counts by output, code and phase, removed outputs or fewer claims; 0 means no detected regression, not a clean audit. A fix elsewhere cannot offset a new fault. Exit 2 for invalid inputs. Multi-run and artifact comparisons are not scored by this gate. Use stable operation and output IDs. The resolved group includes both reduced and eliminated counts.
5. **Share incident**: preview the current Markdown summary before saving. It omits input identifiers, digests, paths and raw events; counts and patterns can still identify an incident. Full JSON and HTML are sensitive. No automatic publishing.

- Compare runs matches operation and output, then aligns event signatures with a longest common subsequence (2 million cell cap). Repeated signatures can admit several alignments. Check the raw events for exact IDs.
- Replay exit codes reflect the current run: **0** clean, **1** findings, **2** invalid input or generation error. Baseline options are paired and optional. For current bytes add the existing artifact flags below. HTML includes both event streams: keep it private. Write to a new file outside the artifact root on a filesystem with hard links.
- Limits per lane: 4,096 events, 16 MiB per export, safe integer sequences up to 2^53−1. Highly repetitive claim/receipt expansions may be rejected. Studio caps JSON requests at 8 MiB and reports at 32 MiB; standalone embedded JSON at 64 MiB. For large traces export a coherent operation with its full evidence, not an arbitrary slice.

### Check expected outputs that never appear in the logs

Ordinary reconciliation starts with recorded intents. If an Agent silently
omits an entire intended output, neither its intent nor its receipt may exist.
A report of zero reconciliation findings does not establish that the whole
task was completed. The independently supplied completion contract closes
this observation-scope gap for an explicit checklist.

```bash
receiptboundary --agent examples/completion/agent.jsonl --receipts examples/completion/receipts.jsonl
receiptboundary-completion --agent examples/completion/agent.jsonl --receipts examples/completion/receipts.jsonl --contract examples/completion/contract.json --format html > completion.html
```

The first command exits **0**: `result.csv` has an independently recorded effect
at sequence 3, before the Agent's claim at sequence 4. The second exits **1**:
the separately declared contract also requires `summary.txt`, but that
identity has no intent, receipt or claim at all. Open `completion.html` to view
the planned-output list and its evidence. The events and expected payloads are
synthetic; the demo does not write either output or connect to a live agent.

- [Completion contract](examples/completion/contract.json) schema has
  `schema_version: 1`, `unexpected: "allow" | "reject"`, and `expected`
  (1–4,096 distinct entries). Each entry explicitly declares
  `run_id`, `operation_id`, `output_id` and boolean `required_claim`.
  Optional `digest` binds a known immutable expected payload, using the
  existing `sha256:` prefix and lowercase hexadecimal value. Supply the
  checklist from trusted workflow requirements, not by deriving it from the
  same observed intent log after execution. Do not copy an actual receipt's
  digest into a missing requirement just to make it pass.
- Required identities need an intent and supported end-of-bundle receipts.
  A required claim must appear; claims are assessed at their own collector
  boundaries, not retrospectively by a later receipt. Unexpected identities
  are distinguished by the configured policy rather than silently reclassified
  as expected outputs. Matching uses exact existing logical identities; no
  inferred filename, sample mapping or temporal matching.
- Reports include both input SHA-256 hashes and the contract SHA-256; select
  JSON (default) for structured evidence. The standalone CLI returns **0**
  for a complete checklist under the chosen contract, **1** for unmet
  completion requirements, **2** for invalid or unsafe input/usage. The original
  receipt audit and its exit semantics remain unchanged. Bounds: 1 MiB contract,
  4,096 explicitly expected outputs, 16 MiB per event stream and 64 MiB report.
- This establishes consistency of supplied evidence with a declared checklist,
  not that the checklist exhausts the real task, a receipt is authentic, a
  missing event proves absence of an effect, or a retry is safe. Keep identifiers
  and input hashes private as needed. No network, model calls, task execution or
  output mutation; shell redirection replaces existing report paths.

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
the default v1 audit does not open the payload. One intent per (run, operation, output);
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
detect omitted events, establish physical execution, validate the actual payload in v1,
guarantee exactly-once execution, or determine whether retrying is safe.
Different provider namespaces must be normalized to globally unique effect IDs.
It loads the bundle in memory; it is intended for modest per-run exports rather
than large-scale telemetry streaming. A valid receipt remains a report from
its supplied source, not proof of real-world state.

## Optional local artifact verification (v2)

The default two-input CLI and `audit(agent_bytes, receipt_bytes)` remain v1:
same JSON schema, text output and exit codes. For an independent check of
supplied payload **bytes at audit time**, opt in with both flags:

```bash
receiptboundary --agent examples/artifact-agent.jsonl --receipts examples/artifact-receipts.jsonl --artifact-manifest examples/artifact-manifest.json --artifact-root examples/artifacts --format json
```

This synthetic example exits 0: a timeout did not erase the receipt and the
supplied CSV bytes match its digest. The manifest is a separate UTF-8 JSON
object, with the SHA-256 hex digests of the exact raw export files (without
a `sha256:` prefix). Every entry binds an exact full effect identity to the
recorded digest and an explicitly relative path under the supplied root.
The example manifest contains:

```json
{
  "schema_version": 1,
  "agent_sha256": "38c1c3ca91ece41ba0e2d47e837b44fba60c51b2570ecdd2c6295212b7750814",
  "receipt_sha256": "6884b5430be768726f9c1539a337fdd673875308dd5827c49c1a5b4bc32b516d",
  "entries": [
    {
      "run_id": "lab-demo-1",
      "operation_id": "export-plate",
      "output_id": "plate-result",
      "effect_id": "file-effect-1",
      "digest": "sha256:16345131a0f8e8740ad788e82800549d26b974e53531fcdc88dedf1bb36a0b6b",
      "path": "plate-result.csv"
    }
  ]
}
```

The file is read and hashed independently using raw bytes. The manifest never
supplies evidence of an effect by itself. Its expected digest must agree with
a recorded receipt, and every mapping must reference an existing receipt
identity. Duplicate JSON keys, entry identities and paths, unknown identities,
stale export hashes, invalid digests, unknown fields and ambiguous paths are
invalid input. The report includes the exact raw manifest SHA-256 for auditing;
it cannot prove that a manifest is authentic, or detect deliberate reassignment
to a different file containing the same bytes.

The v2 JSON report retains v1's historical `outputs` and `unmatched_receipts`
unchanged and adds `reconciliation_has_findings` plus
`artifact_verification`. Its scope is always `audit_time_local_bytes_only`.
Each distinct recorded full effect identity has one entry and all redelivery
references. Reused effect IDs with conflicting identity or digest are not
hashed, even if a path is supplied.

| Status | Meaning |
|---|---|
| `matching` | Supplied file bytes match the digest in the receipt |
| `mismatched` | Supplied file bytes differ from the recorded digest |
| `missing` | Mapped file or parent directory is absent |
| `unmapped` | No manifest mapping was supplied for the recorded identity |
| `receipt_conflict` | Effect ID is reused with conflicting identity or digest; no file read |

In v2, exit 0 requires no reconciliation or artifact findings; exit 1
means either kind of finding. Malformed, unsafe, unreadable or over-limit
input still exits 2 with stderr and no report. A matching file never repairs
an unsupported historical claim, a late receipt, an orphan receipt, or
multiple effects. Conversely, a current mismatch does not retroactively
invalidate what was supported by the supplied records at claim time.
Use the collector sequence only for those historical snapshots.

The optional Python interface is
`audit_artifacts(agent_path, receipt_path, manifest_path, artifact_root)`.
It accepts explicit local paths and returns the same v2 report or raises
`InputError` / `OSError` for invalid or unreadable input.

**Local file boundary.** Artifact verification requires POSIX directory-relative
no-follow file access (intended for Linux/macOS where supported; no weaker
fallback on Windows). Use a dedicated real directory containing only the
payloads you mean to verify. Explicit export/manifest/root paths must not
traverse symlinks (on macOS, aliases such as `/tmp` and `/var` may need their
real absolute paths). Artifact paths use forward slashes; absolute paths,
empty or padded components, dot/traversal components, trailing dots,
backslashes, Windows drive/UNC syntax, controls and excessively long paths
are rejected. Input and payload files must be distinct, regular, single-link
files; symlinks, hardlinks, pipes, directories, and file aliases are rejected.
Only mapped paths are accessed; no file discovery or enumeration. The
implementation opens directories relative to descriptors without following
symlinks and checks file and path identity before/after reading. Use a stable
local directory: these checks are not an atomic filesystem snapshot, do not
protect against hostile simultaneous filesystem modifications, and cannot
establish where or when the bytes were produced.

The v2 manifest limit is 1 MiB / 4096 entries, each input export limit 16 MiB,
each artifact 64 MiB, and total artifact bytes 256 MiB. Artifacts are hashed
in 64 KiB chunks. Over-limit input fails without a partial report. No network,
instruments or payload execution. This is content consistency, not provider
authentication, scientific validation, chronology, or proof of physical action.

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
