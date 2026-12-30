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
摘要由导出者计算，本工具不读取实际内容。同一运行、操作、输出仅允许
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
证明物理运行、验证真实文件内容、保证恰好执行一次，或判断是否可安全重试。
多个提供方必须先将效果 ID 规范化为全局唯一标识。该工具将整包载入内存，
适合规模适中的单次运行导出，不是大型流式遥测系统。有效回执仍是来源报告，
而非对现实状态的证明。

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
