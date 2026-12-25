# 回合与战术层答复模板

L2、L1、L0 的八种规划答复。每种模板在 `examples/编号.json` 里有一份输入示例（input）、一份合格答复（good）和几份反例（bad，附被指出的缺陷）。示例局面是虚构的。

**共同规则**

- 概率、成本、可用量一律写成 `{"value":数,"source":"tool:…"}`。概率来自 `H/vassal/turn.py probability` 或 `H/analysis_tools/task_estimate.py`，资源来自 `H/planning/cli.py summary`，冲突来自 `conflicts`，该请示谁来自 `shortfall`。工具没给的数不写。
- 不写 verified、approved、applied、executed、legal 这类字段。事件战果不等于目标达成，DG 不保证过桥。
- 每份答复带 `evidence`。缺事实时用 wait，不猜。
- 交回前自查：`python -B H/planning/cli.py template IN.json`，IN.json 为 `{"template":"03.37","reply":{…}}`。检查器只看结构、引用和越权标记。
- 计划数据的字段（window、deadline、needs、edges 等）与 `H/planning/README.md` 的计划文件一致，答复通过后可直接并入计划文件，再用 `validate`、`deps`、`conflicts` 核一遍。

| 编号 | kind | 用在什么时候 | 先取什么 |
|---|---|---|---|
| 03.25 | l2-decompose | 回合开始，把 L3 里程碑分解成本回合目标 | 生效的 L3（里程碑、最低保留量）、时序表 |
| 03.26 | l2-classes | 给回合目标定必须、争取、可放弃 | `planning/cli.py table` |
| 03.28 | l2-allocation | 给各目标分配兵力、补给、航空和运输额度 | `summary`、`conflicts` |
| 03.32 | l1-decompose | 把一个回合目标分解成战术任务和依赖 | 回合目标的窗口和额度，`deps` |
| 03.37 | l1-alternatives | 为一项任务提出有实质差异的备选 | `task_estimate.py`、区域工具的路线和补给查询 |
| 03.38 | l1-exit | 写明失败后的降级和退出条件 | 任务的 stop_when、预留清单 |
| 03.39 | l1-tradeoff | 几项任务协同或抢资源时取舍 | `conflicts`、`shortfall` |
| 03.44 | l0-branches | 把确定的动作和条件分支写成预案 | 概率工具给出的战果名、任务的已核准分支 |

## 03.25　L3 到 L2 分解

每个 `objectives` 项写 `id`、`title`、`milestone`（服务于哪个 L3 里程碑）、`class`、`window`（可办理的 SoP 节点）、`deadline`、`success`（可核验的状态），可给 `budget`。本回合不安排的里程碑写进 `not_this_turn` 并说明原因。不新增 L3 里没有的目标；认为需要时上报 L3。

## 03.26　目标分级

`class` 取 must、should、may。must 必须写 `if_missed`（落空的后果，落到哪一层）和 `evidence`（对应的里程碑或硬约束）。may 必须写 `give_up_when`。全部定成 must 等于没有分级，资源冲突时工具无法自动裁定，会全部交回 L2。

## 03.28　回合资源分配

`allocations` 每项写 `objective`、`account`、`amount`、`why`。`reserve` 写各账户本回合不动的保留量。`summary_ref` 和 `conflict_ref` 引用资源汇总和冲突检测的输出。分配后的冲突检测必须为空，或剩下的冲突都有上报。新额度到账前不得动用。

## 03.32　L2 到 L1 分解

`tasks` 每项写 `id`、`title`、`ops`、`window`、`success`、`stop_when`，可给 `needs` 和 `assets`。`edges` 的 `type` 取 after、all、any、mutex、alt、parallel。任务窗口不得越出回合目标的窗口和截止。每项任务至少一条止损条件。

## 03.37　备选方案

至少两个 `candidates`，每个写 `id`、`route`、`payer`、`force`、`method`、`p_success`、`cost`、`after_effect`。路线、付款来源、兵力组合、打法四项全部相同的视为同一方案，只换措辞不算备选。`p_success` 和 `cost` 必须来自工具。已被否决的候选不原样再提。

## 03.38　降级与退出

`degrade` 每项写 `when`、`to`（降级到的任务）、`keeps`（还保住什么）。`exit` 每项写 `when` 和 `action`，取 stop、release、escalate、wait，没有 retry：失败后原样重试不是退出方案。`release` 写任务结束时释放哪些预留。

## 03.39　协同与冲突取舍

`relation` 取 parallel、mutex、after、shared。`conflict_ref` 引用冲突检测或缺口判定的输出。`choice` 写 `keep` 和 `give_way`。`decider` 按 `shortfall` 的结果填。不是 L1 时必须附 `escalate`（上报七项，带结构化的 `ask`），由上级裁决后才生效；同一申请被驳回后没有新依据不再提。

## 03.44　确定性行动与条件分支

`steps` 每项写 `id`、`op`、`params`，只有参数，不含指定骰和另一方的选择。`branches` 每项写 `id`、`after`（挂在哪一步之后）、`if`（用概率工具的战果名描述）、`then`，取 continue、stop、alt、escalate。`unhandled` 只能是 stop：没列出的结果一律停下交回。写 `"for_decider":"L1"`，分支经 L1 核准并写进任务的 branches 后，调度侧才会按 `may_auto` 自动执行到下一个未知结果。
