# ReceiptBoundary

[English](README.md) | **简体中文**

离线核对 Agent 的输出声明与独立导出的效果回执。

工具可能已经提交文件，却在返回时报告错误；工具正常返回也不等于外部输出
已经有独立证据。ReceiptBoundary 分开记录这些事实，并区分声明时采集器已观察到的
证据与整包结束时才出现的证据。

它不是 Agent 运行时、重试管理器、权威台账或签名验证器。
无需网络、模型、仪器或第三方运行依赖。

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
