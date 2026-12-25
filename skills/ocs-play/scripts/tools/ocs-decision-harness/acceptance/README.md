# 独立目标验收层

判断一个目标有没有达成。输入是**验收说明**和**事实快照**，输出是目标状态和结构化证据。不读提出方案的模型对结果的说法，不调用模型，不读写存档。Python 3.6 以上，只用标准库和 jsonschema。

```powershell
$env:PYTHONUTF8 = 1
python -B acceptance/test_acceptance.py -v        # 47 项
```

## 文件

| 文件 | 内容 | TODO |
|---|---|---|
| [goal.schema.json](goal.schema.json) | 验收说明：验收项、期限、失败条件、结局、重开规则、给下级指定的条件、与调度器的对应 | 09.01 09.02 |
| [facts.schema.json](facts.schema.json) | 事实快照，即向战场感知层要的接口 | 09.01 |
| [evaluate.py](evaluate.py) | 条件求值，三值结果加证据 | 09.06–09.09 |
| [goal.py](goal.py) | 目标状态推进、保持、期限、终止记录、重开、证据、上下级继承、各层形状要求 | 09.02 09.06–09.14 |
| [lifecycle.json](lifecycle.json) | 状态转换表，以及状态到验收结论、到调度器事项结局的对应 | 09.10 |
| [levels.json](levels.json) | 各层目标的形状要求，可按对局替换 | 09.06–09.09 |
| [layers.py](layers.py) | 技术执行、规则合法性、动作效果三层 | 09.03–09.05 |
| [rules/ocs-core.sample.json](rules/ocs-core.sample.json) | 规则集写法示例 | 09.04 |
| [evidence.schema.json](evidence.schema.json) | 证据记录 | 09.12 09.14 |
| [notify.py](notify.py) | 转成调度器报回字段和依赖管理器事件 | 09.15 |
| [confirm.py](confirm.py) | 请示、答复校验、复核意见校验。模板在 [ocs-review/acceptance-confirm.md](../../.agents/skills/ocs-review/acceptance-confirm.md) | 09.16 |
| [cli.py](cli.py) | 命令行，含调度器核算工具入口 | 09.15 |
| [examples/](examples) | 桥头样例（虚构数据）、三层样例、请示样例 | |

## 事实快照

事实由战场感知层提供。验收器只按路径取值，格号、单位名、资源名都只是键，不认识任何具体模组。

```json
{"snapshot": "盘面指纹", "provider": "perception@0.1", "clock": {"turn": 1, "sop": 8, "point": "end"},
 "viewer": "Axis",
 "hexes": {"B20.25": {"control": "Axis"}},
 "units": {"A2": {"side": "Allied", "hex": "B21.26", "steps": 2}},
 "resources": {"D1": {"T": 2}},
 "events": [{"id": "T1.010", "type": "combat", "result": "retreat"}],
 "values": {"vp": {"Axis": 0}},
 "complete": ["units", "events"],
 "unknown": [["hexes", "C34.12"]]}
```

- `snapshot` 要与调度器的盘面指纹一致，核算工具据此拒绝过期事实。
- `provider` 不接受以 model 开头的来源。
- `complete` 列出对视角方已列全的节。只有列全的节，没查到才算没有；否则数量类条件只给得出下界。
- `unknown` 列出视角方看不到的路径前缀。读到这些路径一律记 unknown。
- `clock.point` 缺省 start，节点末核对时给 end。期限缺省取 end。

## 条件写法

| 写法 | 含义 |
|---|---|
| `{"control": "B20.25", "by": "Axis"}` | 某格的控制方 |
| `{"unit": "X1", "at": ["B20.25", "B20.26"]}` | 单位在某格或某几格之一 |
| `{"unit": "X1", "field": "steps", "op": ">=", "value": 2}` | 单位的某个字段 |
| `{"resource": "T", "holder": "D1", "op": ">=", "value": 2}` | 某持有者的资源数量 |
| `{"event": {"type": "combat", "result": "retreat"}}` | 发生过这样的事件，可加 op、value 比较次数 |
| `{"count": "units", "where": {"side": "Allied", "hex": {"op": "in", "value": [...]}}, "op": "==", "value": 0}` | 某一节里符合条件的条目数 |
| `{"fact": ["values", "vp", "Axis"], "op": ">=", "value": 12}` | 任意路径的事实。value 可写 `{"ref": 路径}` 与另一项事实比较 |
| `{"goal": "T1B", "is": "achieved"}` | 另一个目标的验收状态，由验收器填入 |
| `{"all": [...]}` `{"any": [...]}` `{"not": ...}` `{"at_least": 2, "of": [...]}` | 组合，按三值逻辑 |
| `{"informal": "敌军已无力反击", "ask": "player"}` | 程序判不了，交人确认 |

每条都可带 `requires`：必须看得到的事实路径。看不到时该条件记 unknown，count 则视为清单不完整。

求值结果取 met、unmet、unknown。事实缺失、被遮住或类型不合都是 unknown，不当作不成立。

## 验收说明

```json
{"id": "T1B", "level": "L1", "rev": 1, "title": "使桥头能够通行",
 "parent": "P1", "parent_rev": 1, "issued_by": "L2:1", "authority": ["player", "L2:1"],
 "window": {"from": {"turn": 1, "sop": 7}, "deadline": {"turn": 1, "sop": 8}},
 "criteria": [
   {"id": "defender-out", "source": "parent", "condition": {...}},
   {"id": "route-open", "source": "parent", "mode": "hold", "hold": {"until": {"turn": 1, "sop": 8}}, "condition": {...}},
   {"id": "air-kept", "required": false, "condition": {...}}],
 "fail_when": [{"id": "reserve-touched", "condition": {...}}],
 "reopen": {"watch": ["route-open"], "until": {"turn": 1, "sop": 8}, "max": 1},
 "bind": {"item": "bridge", "invalidate": ["L2:1"]}}
```

- **mode**　instant 期限前任一次成立即可，成立后锁定（`latch` 为 false 时每次重验）。hold 要从成立起保持到 `hold.until`，中途不成立则重新计。at 在指定时点判一次并锁定。
- **by**　单项期限，过期未成立记 missed。L3 的里程碑用 `milestone: true` 加 `by`。
- **required**　非必需项只计入进度，不影响达成。
- **fail_when**　任一成立即失败，如动用了禁用的预留。
- **outcomes**　按顺序取第一个成立的结局，用于 L4 的各级胜利。期限前的结果标 provisional。
- **delegates**　上级给下级指定的条件。`goal.inherit` 并进下级草案，`goal.check_inheritance` 检查下级有没有删、改、推迟。只改措辞不算改动。
- **bind**　对应的调度器事项和要重评的计划键。

各层的形状要求在 levels.json：L1、L2 要有上级和期限，L2 的窗口在同一游戏回合内，L3 至少一项里程碑，L4 的条件由玩家确定。`goal.validate_spec(spec, parent, levels)` 返回缺陷列表。

## 状态

| 状态 | 含义 | 验收结论 | 调度器事项结局 |
|---|---|---|---|
| draft | 已拟定未下达 | unmet | deferred |
| active | 生效，尚未达成 | unmet | deferred |
| holding | 条件已成立，在保持期内 | unmet | deferred |
| awaiting | 证据不足或须人确认 | unknown | deferred |
| achieved | 达成 | met | done |
| partial | 部分达成后终止 | partial | failed |
| failed | 失败条件成立，或必需项过了单项期限且毫无进展 | unmet | failed |
| expired | 到期一项未成 | unmet | failed |
| cancelled | 有权方取消 | unmet | dropped |

转换表在 lifecycle.json，表里没有的转换一律拒绝。程序触发的事件：met、hold_started、hold_complete、hold_broken、condition_lost、insufficient、resumed、fail_condition、criterion_missed、deadline、reopen。有权方的命令：activate、cancel、reopen、revise，须写 by、at、reason，by 不在 `authority` 里的拒绝。

要点：

- 预案执行完、战斗事件完成，都不等于目标达成。只有验收项成立才转 achieved。
- 到期时还有项无法判定且没有确定未成的项，转 awaiting 而不是 expired。
- partial、failed、expired、cancelled 都留终止记录：原因、时点、已成项、未成项、未判定项、进度、留给上级的 `carry`。
- 达成后 `reopen.watch` 里的条件丢失：在 `reopen.until` 之前且没超过 `max` 次就重开，只重验丢失的项；过了时限或超过次数不重开，只通知一次，交有权方决定。看不到时不重开。
- revise 换新版验收说明。条件没变且已锁定成立的项保留，其余重验。

## 用法

验收目录 DIR：`goals/<目标>.json` 验收说明，`state/` 状态，`facts.json` 最近的事实快照，`evidence.jsonl` 证据，`requests.json` 待确认请示，`confirm.json` 已校验的确认。

```powershell
$a = 'acceptance/cli.py'; $ex = 'acceptance/examples'
python -B $a validate $ex/bridge/goals/T1B.json --parent $ex/bridge/goals/P1.json
python -B $a inherit PARENT.json DRAFT.json
python -B $a eval COND.json FACTS.json
python -B $a step DIR --facts FACTS.json --kind CLOSE --instruction INS.json
python -B $a command DIR CMD.json
python -B $a reply DIR REPLY.json
python -B $a review DIR MEMO.json
python -B $a technical RECEIPT.json --start S --batch-sha SHA
python -B $a rules RULESET.json ACTIONS.json BEFORE.json AFTER.json
python -B $a effects EXPECT.json BEFORE.json AFTER.json
```

桥头样例（先把 `examples/bridge/goals` 复制到一个临时目录 DIR）：

| 快照 | 盘面 | T1B | P1 |
|---|---|---|---|
| facts-1-retreat | 守军退出桥头，另一敌军仍在通路上 | active，defender-out 成立，route-open 未成立，证据指出 A2 | active |
| facts-2-open | 敌军离开通路 | holding | active |
| facts-3-held | 移动结束，通路仍通 | achieved | achieved |
| facts-3-lost | 移动结束前敌军回到通路 | partial，carry 为 route-open | partial，计划 L2:1 要求重评 |

`step` 的输出：`goals` 各目标状态、结论、证据号、进度；`requests` 待确认请示；`dependency` 给依赖管理器的事件；带 `--kind` 时 `scheduler` 是可直接并进报回的片段。同样的输入得到同一个证据号，重复验收不重复记。

Python 里直接用：

```python
import goal, notify
res = goal.step_all(specs, states, facts, confirm)      # {目标 id: {state, evidence, events, notes, requests}}
frag = notify.to_scheduler('CLOSE', specs, res, close_instruction)
```

## 四层分开记

| 层 | 函数 | 结论 |
|---|---|---|
| 技术执行 | `layers.technical(receipt, expect)` | pass、fail、unknown。核对由调度器和回执核验器完成，这里归一并复核：不自称已核验、有终点指纹、起点和批次指纹相符、事件号不重复 |
| 规则合法性 | `layers.rules(ruleset, actions, before, after)` | legal、illegal、undetermined |
| 动作效果 | `layers.effects(expect, before, after)` | achieved、partial、not_achieved、violated、unknown，另列预期之外的变化和被改动的保护项 |
| 目标实现 | `goal.step` | 见上 |

前三层用 `layers.bundle` 打包后交给 `goal.step(..., layers=...)`，只随证据存档，不参与目标判定。

规则集是数据：每条规则写 `applies`（适用的动作）、`on`（在动作前还是动作后的盘面上核）、`require`（条件，用 `["action", 字段]` 引用动作本身）和 `cite`（出处）。只有写进 `covers` 的动作类型才可能得到 legal，其余没查出问题的记 undetermined。**现有的 ocs-core.sample.json 只是写法示例**，三条通用不变量，出处未逐条核对，covers 为空。各游戏的规则集要另建并核对出处。

## 接调度器

**核算工具**　在 game.json 的 tools 里登记：

```json
{"tools": {"check:L1": ["python", "-B", "acceptance/cli.py", "check", "DIR"]}}
```

调度器把 `{instruction, report, snapshot}` 从标准输入交给它，读回 `{"ok": true}` 或 `{"ok": false, "defects": [{"id", "text"}], "by": "tool:acceptance"}`。它做两件事：

- 报回 `done` 时，事项绑定的目标须已由事实验收为达成，且 `facts.json` 的 snapshot 等于调度器盘面。否则给出未成的验收项。事项没有绑定目标时拒绝，加 `--allow-unbound` 放行。
- 提案带 `proposal.acceptance`（下级验收说明）时，校验格式、层级要求和上级指定的条件。

核算不落盘，也不看 report 里的 input 和模型的说明。缺陷号形如 `accept:T1B:route-open:unmet`，同一缺陷号再次出现不算新反例。

**通知**　`notify.to_scheduler(kind, specs, results, instruction)` 生成对 SURVEY、CLOSE、TOOL、VALIDATE 的报回片段，`notify.merge` 并进调用方自己的报回：

| 字段 | 内容 |
|---|---|
| facts | 每个目标一项 `accept:<目标>` = 状态。事项把它列进 watch，状态变了才算新依据 |
| events | 发生转换的目标各一个事件号 `accept:<目标>:<新状态>:<证据号>` |
| invalidate | 目标 failed、expired、partial、重开或条件丢失、单项过期时，`bind.invalidate` 里的计划键。状态没变不重复给 |
| resolve | 仅 CLOSE。指令 unresolved 里绑定了目标的事项，按上表给结局 |
| status、defects | 仅 TOOL。事项绑定的目标达成才 ok |

`notify.to_dependency(specs, results)` 给依赖管理器：`goal_status`（目标、层级、上级、牵连的计划、新旧状态、证据号、未成项）和 `goal_note`（条件丢失、单项过期、保持中断、保持期内未核实）。

## 边界

- 事实接口已定，战场感知层尚未接上，现在用自带样例事实测试。真实盘面上的字段名以对方交付为准，验收说明里的路径随之调整，不需要改代码。
- 规则层只有框架和写法示例，没有任何游戏的可用规则集。
- 保持条件只在被调用时核一次。两次核对之间的变化要靠事实层的事件或更密的调用发现，证据里有每次核对的时点。
- 调度器目前不会在 SURVEY、CLOSE 时自动调用验收，需要运行层在这两类指令上调用 `step` 并把片段并进报回。
- 目标状态存在验收目录里，没有写进记忆库记录。记忆库 schema 已为 grand、strategy、turn、task 加了可选的 `acceptance` 字段，写入由调用方用记忆库的补丁命令完成。
- 依赖管理器的事件格式是这里单方面定的，尚未与模块 03 联调。
