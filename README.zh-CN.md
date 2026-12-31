# ReceiptBoundary

[English](README.md) | **简体中文**

离线核对 Agent 的输出声明与独立导出的效果回执。

工具可能已经提交文件，却在返回时报告错误；工具正常返回也不等于外部输出
已经有独立证据。ReceiptBoundary 分开记录这些事实，并区分声明时采集器已观察到的
证据与整包结束时才出现的证据。

它不是 Agent 运行时、重试管理器、权威台账或签名验证器。
无需网络、模型、仪器或第三方运行依赖。

## 回放工作台 · 0.7

**导出超时了，重试后到底写了几份？** 把 Agent 的说法和存储端回执放在一起检查。不需要模型密钥、数据库或外部服务。在项目根目录使用 Python 3.10 及以上版本：

```bash
python -m pip install .
receiptboundary-studio
```

打开终端打印的本机临时地址。先看 **results.csv → Compare runs**：第二步从正常返回变成了超时。切回 **Replay** 点第 12 条声明，此时还没收到回执。第 13、14 条记录显示两个不同的副本，并非同一回执的重复投递。**Audit evidence** 可以查看源文件行号、内容摘要和声明时的证据。

| 演示输出 | 排查重点 |
| --- | --- |
| index.json | 正常对照：声明前已有一条回执。 |
| summary.csv | 第 7 条先报成功，第 8 条才拿到证据。 |
| results.csv | 写入后响应丢失，引发重试。内容相同，副本 ID 不同。 |
| report.txt | 同名文件阻止创建目录，Agent 在报错后仍宣称成功，没有回执支持。 |

点击 **Import logs**，为每次运行分别选择或拖入下文约定的两份 UTF-8 JSONL 文件，不直接接受任意框架的原始日志。本机进程在内存中核对，刷新恢复演示，Ctrl+C 停止服务。请勿分享临时地址或通过代理暴露服务。导出的 JSON 是两次运行的审计报告，不是可重新导入的事件流。

### 进程重启后接着查

进程退出后内存记录就会消失。如果写入进程退出时观察器还没收到结果，可以改用本机 SQLite 日志。[示例](examples/journal.py) 真实写入文件，模拟响应丢失，再重新打开日志并读回文件。请使用新目录名。

```bash
python examples/journal.py journal-demo
receiptboundary-journal inspect journal-demo/capture.sqlite
receiptboundary-journal export journal-demo/capture.sqlite --output recovered
receiptboundary-studio --journal journal-demo/capture.sqlite
```

打开终端打印的本机地址，点 **Refresh journal**。初始界面是演示数据，点击后才读取同一时点已提交的记录，不自动轮询。浏览器不能指定数据库路径。刷新失败时保留原界面。切换快照前请先下载调查笔记。

- 在启动多个写入者前初始化一次：`receiptboundary-journal init run.sqlite --run-id run-1`。各进程用 `from receiptboundary.journal import DurableCapture` 导入，再用 `capture = DurableCapture("run.sqlite", "run-1")` 打开。Agent、观察器、快照和导出接口与内存版一致。
- 序号代表采集事务提交顺序，**不代表外部写入顺序**。提交结果不确定时不要盲目重试。若崩溃后 SQLite 需要回滚恢复，先用原运行 ID 以可写方式重开可信日志，再进行只读检查。
- 只使用可信本地文件。未加密、不防篡改，不适合网络共享盘。每库一次运行，至多 4096 个事件、每条数据流 16 MiB。数据库和附属文件都需保密。导出两份文件不是原子操作，中断后请丢弃不完整的导出。日志命令返回 0 表示操作成功，2 表示出错，不代表审计结论。

### 排查一次数据库提交超时

两边看到的都是超时后重试成功，**但只有一边写了两份**。安装后在仓库根目录运行，使用未占用的输出路径。程序在真实 SQLite 事务提交完成后模拟响应丢失，再用独立连接读取已提交的行。保护组给操作标识加唯一约束，若相同标识对应不同内容则拒绝复用。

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

预期分别写入 **6 行和 3 行**。打开 `retry.html`，点 **Compare runs** 查看多出的回执。由于当前运行有异常，`case open` 和 `sarif` 会返回 1，请逐条执行。打包和历史分析成功时返回 0，不代表审计无异常。输入无效返回 2。Shell 重定向会覆盖同名文件。

| 操作 | 说明 |
| --- | --- |
| **Import logs → Portable case** | 校验原始数据长度和 SHA-256，再重新审计。命令行打包还可附 `--otel`。包内含完整原始数据，包括界面过滤掉的敏感追踪属性，未经加密，不能验证发送方身份。不含制品文件、旧结论或笔记。每个成员限 16 MiB，整包限 112 MiB；工作台请求上限仍为 8 MiB。 |
| **Bookmark event → Bookmarks** | 给事件加笔记并跳回证据，关闭前请下载。导入时核对当前与基线的 Agent 和回执哈希及事件标识，不绑定遥测或制品。JSON 包含笔记正文和原始标识。回放时左右键切换，Esc 暂停。 |
| **OpenTelemetry → Call tree** | 在内置演示中查看嵌套调用。直接子调用的重叠区间只算一次。标记缺失父节点和循环引用。跨服务或时间异常时可能不估算覆盖时间。时间条不是 CPU 用时或因果关键路径。 |
| **History** | 按指定顺序提供至多 64 对日志（总计 64 MiB、10 万单元格）。完全重复的输入只算一次；同一运行 ID 对应不同输入则拒绝。**0** 表示已观测但没发现该问题，**—** 表示未覆盖。同一故障可能影响多个检查项。报告含原始标识。 |
| **SARIF 2.1.0** | 本地导出可靠性问题，定位到 JSONL 实际行号。对已纳入版本控制的输入请显式指定仓库相对路径。不自动上传，不将问题归因到源码。分享前检查路径和计数。 |

### 在本地复现故障

```bash
receiptboundary-replay --demo --output demo.html
python examples/reproduce.py capture
receiptboundary-replay --agent capture/agent.jsonl --receipts capture/receipts.jsonl \
  --baseline-agent capture/baseline-agent.jsonl --baseline-receipts capture/baseline-receipts.jsonl \
  --output incident.html
```

生成的 HTML 可离线打开，不需要运行服务。两条回放命令预期均返回 **1**。每次请使用新的文件名和目录名。Agent、数据和响应丢失是模拟的，文件写入和建目录失败是真实的。观察器在同一进程中另行读取磁盘，不构成独立信任来源。可在 `capture/incident/results.csv/` 查看两份副本。

### 从运行采集到 CI 检查

接着上面的复现实验运行。第一条命令单独演示 [Python 采集 SDK](examples/capture_export.py)，其余命令使用 `capture/` 中的故障数据。遥测导入返回 0；回放、回归检查和摘要导出均预期返回 1，代表发现问题。每次使用新的输出名称。

```bash
python examples/capture_export.py sdk-run
receiptboundary-otel --input examples/traces.json --agent capture/agent.jsonl --receipts capture/receipts.jsonl
receiptboundary-replay --agent capture/agent.jsonl --receipts capture/receipts.jsonl --otel examples/traces.json --output traced.html
receiptboundary-gate --agent capture/agent.jsonl --receipts capture/receipts.jsonl \
  --baseline-agent capture/baseline-agent.jsonl --baseline-receipts capture/baseline-receipts.jsonl --format json
receiptboundary-share --agent capture/agent.jsonl --receipts capture/receipts.jsonl --output incident.md
```

1. **采集 SDK**：`receiptboundary.capture.Capture(run_id)` 为 Agent 和观察器分配统一序号。用 `snapshot()` 同时获取两份记录，或导出到新目录。单进程内存采集，线程安全，不是持久化日志。应另外检查存储端，工具返回不等于回执。
2. **All events → Triage**：跨输出筛选，点击跳转到对应声明或回执。同一问题可能同时影响意图和声明，演示中 3 个异常输出对应 5 条诊断。每条最多保留 32 个证据引用，核查建议不等于已查明原因。
3. **OpenTelemetry**：在 Import logs 中选填当前运行的 [OTLP JSON](https://opentelemetry.io/docs/specs/otlp/) 或指定 `--otel`。支持 resourceSpans 对象或 JSONL、十六进制 ID 和数字状态码，最多 4096 个 span、16 MiB。使用字符串属性 `receiptboundary.run_id`、`receiptboundary.operation_id`、`receiptboundary.output_id`、`receiptboundary.attempt_id`。只有唯一精确匹配才关联到工具调用。耗时不决定采集顺序或审计结论。服务名和追踪 ID 可能敏感，演示遥测为合成数据。
4. **回归检查**：两侧各提供一次运行的 v1 证据。按输出、代码和阶段比较，问题计数增加、输出消失或声明数量减少均返回 1；0 仅表示未检测到回归，不代表没有遗留问题。其他地方的修复不能抵消新增问题。输入无效返回 2。多运行或含制品核验的报告不参与门禁判定。跨运行需使用稳定的操作与输出标识。resolved 包括计数下降和完全消除两种情况。
5. **Share incident**：先预览当前运行的 Markdown 摘要，再决定是否保存。省略原始标识、摘要哈希、路径和事件正文，计数和模式仍可能暴露身份。完整 JSON 和 HTML 包含敏感数据，不会自动发布。

- Compare runs 先匹配操作和输出，再按事件特征用最长公共子序列对齐（最多 200 万个单元格）。重复事件可能有多种对齐方式，请回看原始事件核实 ID。
- 退出码只取决于当前运行：**0** 无发现、**1** 有发现、**2** 输入或生成失败。基线文件可成对省略。核对当前文件字节请加下文的制品参数。HTML 内含两份运行的事件，请妥善保管。保存到制品根目录外支持硬链接的文件系统，不覆盖旧文件。
- 每次运行最多 4096 个事件、每个导出文件 16 MiB，序号上限为 2^53−1。过多的声明与重复回执组合可能被拒绝。工作台的 JSON 请求上限为 8 MiB，返回报告上限为 32 MiB；离线 HTML 内嵌 JSON 上限为 64 MiB。大日志应按完整操作和关联证据导出，不要任意截断。

### 核查完全没有出现在日志中的预期输出

普通对账始于已记录的 intent。如果 Agent 漏掉一项完整的预期输出，
其 intent 和回执可能都不存在。因此对账零发现并不代表整个任务已经完成。
独立提供完成契约，可以针对明确声明的清单补上这一观察范围缺口。

```bash
receiptboundary --agent examples/completion/agent.jsonl --receipts examples/completion/receipts.jsonl
receiptboundary-completion --agent examples/completion/agent.jsonl --receipts examples/completion/receipts.jsonl --contract examples/completion/contract.json --format html > completion.html
```

第一条命令退出码为 **0**：`result.csv` 在第 3 条采集事件有独立记录的
效果回执，第 4 条才由 Agent 声称成功。第二条退出码为 **1**：另行声明的
契约还要求 `summary.txt`，但这个身份连 intent、回执和声明都没有。
本地打开 `completion.html` 查看预期输出清单及证据。
示例事件和预期内容都是合成数据，不实际写入这两个输出，也不连接真实 Agent。

- [完成契约](examples/completion/contract.json) 包含 `schema_version: 1`、
  `unexpected: "allow" | "reject"` 与 `expected`（1–4,096 项不重复的输出）。
  每项明确声明 `run_id`、`operation_id`、`output_id` 及布尔值
  `required_claim`。可选 `digest` 使用现有的 `sha256:` 前缀和小写
  十六进制值，绑定已知的预期不可变内容。清单应来自可信的工作流需求，
  而不是从执行后的同一份 intent 日志反推；不能为了符合契约直接把实际
  回执中的摘要填入缺失的预期约束。
- 必需身份需要有 intent 和整包结束时获证据支持的回执。
  要求的声明必须存在，并按声明自己的采集序号边界检查证据，
  不能用后来出现的回执倒推当时已经有证据。按照配置策略区分意料外的身份，
  不悄悄视为已计划输出。使用现有逻辑身份精确匹配，不推断文件名、样本映射
  或时间关系。
- 报告包含两份输入的 SHA-256 和契约的 SHA-256；选择默认 JSON
  可获得结构化证据。独立 CLI 返回 **0** 表示按照给定契约清单完成，
  **1** 表示完成要求不满足，**2** 表示输入或参数无效或不安全。
  原有回执对账及其退出码不变。限制：契约 1 MiB、预期输出 4,096 项、
  每份事件流 16 MiB，报告 64 MiB。
- 该功能只验证提供的证据与声明清单是否一致，不能证明清单覆盖真实任务的
  全部需求、回执真实、缺失事件意味着未发生效果、或允许安全重试。
  按需要保管私有标识和文件指纹。不联网、不调用模型、不执行任务、
  不修改输出；Shell 重定向可能覆盖旧报告路径。

## 快速开始

Python 3.10+，在本地仓库目录中运行：

```bash
python -m pip install .
receiptboundary --agent examples/agent.jsonl --receipts examples/receipts.jsonl
receiptboundary --agent examples/agent-early.jsonl --receipts examples/early-receipts.jsonl --format json
receiptboundary --agent examples/agent.jsonl --receipts examples/no-receipts.jsonl
```

全部为合成示例。第一个退出码为 1（证据晚到），第二个为 0，
第三个为 1（没有匹配回执）。第一个输出：

```text
ReceiptBoundary v1 | outputs=1 | unmatched receipts=0
"demo-1" / "export-7" / "result.csv"
  tool 2: tool_error
  claim 3: at claim=not confirmed (no matching effect); by end=supported
  intent by end=supported
FINDINGS
```

错误不能抹去回执，回执也不能抹去错误。晚到回执不能倒推声明时已有证据；
缺少匹配证据并不代表事情没有发生。

## 输入契约 v1

两个 UTF-8 JSONL 文件共享一个可信的采集器顺序。每个非空行是对象，
序号为全局唯一的正整数，单文件内部严格递增。采集器按记录实际到达或其
真实捕获的可见性边界编号，不能把生产者时间戳排序后当作声明时证据。

每个事件均要求以下字段：

| 字段 | 类型 | 含义 |
|---|---|---|
| `seq` | 整数 | 可信采集顺序 |
| `kind` | 字符串 | 下述事件类型 |
| `run_id` | 标识符 | 特定执行，不能复用旧回放标识 |
| `operation_id` | 标识符 | 跨重试的逻辑操作 |
| `output_id` | 标识符 | 该操作预期仅出现一次的输出 |

各类事件额外必填字段：

| 文件 | 类型 | 字段 |
|---|---|---|
| Agent | `intent` | `digest` |
| Agent | `tool_outcome` | `attempt_id`、`outcome` |
| Agent | `claim` | `digest` |
| 回执 | `effect` | `effect_id`、`digest` |

标识符为非空精确字符串（无首尾空白、控制字符）。摘要格式为
`sha256:` 加 64 位小写十六进制，指不可变的预期内容/版本，而非可变文件名。
摘要由导出者计算，默认 v1 核对不读取实际内容。同一运行、操作、输出仅允许
一个意图；声明、工具结果必须有先前意图。意图之前的回执被标记为异常。
未匹配回执独立报告，不猜测其归属。Agent 与回执文件必须分别提供。
不同逻辑效果的效果 ID 在提供方导出中全局唯一（包括不同运行）；
同一效果的重复投递使用相同 ID。

工具状态可取 `transport_ack`、`api_completed`、`tool_result`、
`tool_error`、`timeout`、`unavailable`、`action_succeeded`、
`action_failed`。它们只是被记录的报告状态，不构成效果证据。
外部协议事件应先规范化；本版不提供适配器。

## 核对与输出

对每个声明，分别在声明时和整包结束时验证运行、操作、输出、摘要，
要求一个匹配的不同效果 ID，不存在同 ID 矛盾复用、意图前回执或同一输出的
额外效果。相同 ID 及相同身份/摘要的重复投递不是第二次效果。
晚出现的矛盾只影响后续快照，不倒改此前快照。声明摘要须等于意图摘要。
JSON 报告包含原文件 SHA-256、物理行号、采集顺序、工具结果、
未匹配回执与两个证据快照。没有声明时不会虚构声明。

退出码：0 = 所提供记录无核对发现；1 = 有核对发现（包括无支持的声明、
非预期回执、未确认的意图）；2 = 输入无效或无法读取，仅 stderr 报错，
不生成报告。工具报告错误本身不等于核对异常。

**边界：** 每个逻辑输出只有一个不可变的预期效果。本工具仅离线核对可信且
已规范化的数据包，不能验证回执作者真伪、证明模型实际看见证据、检测被遗漏记录、
证明物理运行、在 v1 中验证真实文件内容、保证恰好执行一次，或判断是否可安全重试。
多个提供方必须先将效果 ID 规范化为全局唯一标识。该工具将整包载入内存，
适合规模适中的单次运行导出，不是大型流式遥测系统。有效回执仍是来源报告，
而非对现实状态的证明。

## 可选本地文件核验（v2）

默认双输入 CLI 及 `audit(agent_bytes, receipt_bytes)` 仍使用 v1，
JSON 格式、文本输出和退出码保持不变。若需独立核对**审计时**所提供文件的
实际字节，同时传入两个可选参数：

```bash
receiptboundary --agent examples/artifact-agent.jsonl --receipts examples/artifact-receipts.jsonl --artifact-manifest examples/artifact-manifest.json --artifact-root examples/artifacts --format json
```

该合成示例退出码为 0：超时不抹去回执，所提供 CSV 的字节也匹配回执摘要。
清单为独立 UTF-8 JSON 对象，原始导出文件的 SHA-256 为小写十六进制字符串
（不带 `sha256:` 前缀）；每条映射用完整效果标识关联回执中的摘要和
指定根目录下的明确相对路径。示例清单为：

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

文件按原始字节读取并重新计算摘要。清单本身不构成效果证据，映射的摘要须
等于对应回执中的摘要，映射标识须存在于回执中。重复 JSON 键、重复身份或路径、
未知标识、过期导出摘要、无效摘要、未知字段和模糊路径均视为无效输入。
报告包含原始清单 SHA-256 供核对，但不认证清单真伪，也不能识别故意替换为
内容完全相同的其他文件。

v2 JSON 保留原有历史 `outputs` 和 `unmatched_receipts`，
并新增 `reconciliation_has_findings` 与 `artifact_verification`。
核验范围固定为 `audit_time_local_bytes_only`。每个不同的完整效果标识仅
产生一条核验记录，保留全部重复投递的来源引用。若效果 ID 被用于矛盾身份或摘要，
即使给出路径也不读取文件。

| 状态 | 含义 |
|---|---|
| `matching` | 所提供文件字节匹配回执中的摘要 |
| `mismatched` | 所提供文件字节不匹配回执摘要 |
| `missing` | 映射文件或其父目录不存在 |
| `unmapped` | 回执身份没有提供清单映射 |
| `receipt_conflict` | 效果 ID 存在身份或摘要冲突；未读取文件 |

v2 退出码 0 要求原有核对和文件核验均无异常，1 表示任一环节有发现。
输入无效、不安全、无法读取或超出限制则退出 2，仅 stderr 报错，不生成报告。
当前文件匹配不能修复历史证据不足的声明、晚到回执、孤立回执或多个效果；
当前文件不匹配也不会倒改当时已有的回执证据。历史快照仍仅以采集器顺序为准。

可选 Python 接口为
`audit_artifacts(agent_path, receipt_path, manifest_path, artifact_root)`，
接收指定的本地路径，返回相同 v2 报告；输入无效或不可读取时抛出
`InputError` 或 `OSError`。

**本地文件边界：** 文件核验要求 POSIX 目录描述符相对打开且禁止跟随符号链接
（适用于支持此能力的 Linux/macOS；Windows 不采用弱化的替代方案）。
请使用专用真实目录，只放入待核验文件。显式的导出、清单、根目录路径均不能经过
符号链接（macOS 中 `/tmp`、`/var` 可能需要使用真实绝对路径）。文件路径
用正斜杠分隔；禁止绝对路径、空路径段、首尾空白、点或穿越路径段、末尾点、
反斜杠、Windows 盘符/UNC、控制字符及过长路径。输入及文件必须为不同的普通
单硬链接文件，拒绝符号链接、硬链接、管道、目录及文件别名。
只访问清单所映射的路径，不搜索或遍历其他文件；基于目录描述符逐级打开，
并在读取前后核对文件与路径身份。请在稳定的本地目录中运行：本工具不是
原子文件系统快照，无法防御恶意并发修改，也不能确定字节何时、何处生成。

v2 限制：清单最多 1 MiB、4096 条映射；单个输入导出最多 16 MiB；
单个文件最多 64 MiB，所有文件合计最多 256 MiB。文件按 64 KiB 分块哈希，
超限不返回部分报告。无网络、真实仪器或文件执行。本功能核对内容一致性，
不认证提供方、不判断实验科学有效性、不证明历史时间或物理动作。

## 为什么有用

[MCP Tasks 规范（2026-07-28）](https://github.com/modelcontextprotocol/ext-tasks/blob/main/specification/2026-07-28/tasks.md#task-execution-errors)
区分已完成但包含工具错误的任务和底层 RPC 失败。二者均不被本工具视为
独立效果证据。上述示例是合成的，不意味着 MCP 规范要求先提交再报错。
类似区分可用于实验室软件导出及仿真结果；本版不包含硬件控制或 MCP/ROS 集成。

## 开发

```bash
python -m pip install .
python -m unittest discover -s tests -v
```

MIT 许可证。使用 AI 辅助开发，测试和示例均为合成数据。
