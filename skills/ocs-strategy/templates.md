# 战略层答复模板

L4、方向协调和 L3 的七种规划答复。每种模板在 `examples/编号.json` 里有一份输入示例（input）、一份合格答复（good）和几份反例（bad，附被指出的缺陷）。示例局面是虚构的。

**共同规则**

- 先取数再写。兵力、补给、配额、冲突和影响范围用工具取，答复里引用工具输出，不自己估。概率、成本、可用量、兵力比这类数字一律写成 `{"value":数,"source":"tool:…"}`。
- 不写 verified、approved、applied、executed、activate、legal 这类字段。核算结论由工具给出，批准由有权方给出。
- 每份答复带 `evidence`，列出请求字段、事件号、规则条文或工具输出的编号。请求里没有的事实写进 `unknowns`，不当作已知。
- L4 和方向协调默认归玩家。这两层的答复只是建议，写 `"for_decider":"player"`，由玩家在方向台或用 `org.cjs` 落实。
- 交回前自查：`python -B H/planning/cli.py template IN.json`，IN.json 为 `{"template":"03.06","reply":{…}}`。返回 `ok:false` 时按 defects 逐条改，不要换措辞重交。检查器只看结构、引用和越权标记，不代表方案合理。
- 没有新事实、反例或实质不同的候选时不重写旧结论。

| 编号 | kind | 用在什么时候 | 先取什么 |
|---|---|---|---|
| 03.02 | l4-candidates | 开局或玩家要求时，从胜利条件整理可选总战略 | context 里的 M5 规则、剧本胜利条件、回合上限 |
| 03.04 | l4-feasibility | 评估一个总战略要多少资源、够不够 | `l3.cjs request` 的 totals 和各方向数字，`planning/cli.py summary` |
| 03.06 | l4-portfolios | 比较几种激活组合 | 各组合的 03.04 答复 |
| 03.09 | org-directions | 按兵力、轴线和补给提出方向划分 | L3 请求里的 own、enemy、supply、flanks，`org.cjs goals` |
| 03.11 | org-reorg | 提议拆分、合并或撤销方向 | `org.cjs scope`、`org.cjs accounts`，方案里的任务和申请 |
| 03.21 | l3-impact | 战损、增援或战术结果出来后，判断对本方向 L3 的影响 | 指令的 changed 和 new_evidence，`l3.cjs scope` |
| 03.23 | l3-ratio | 局部复评要动到全局配比或别的方向 | `org.cjs accounts`，`planning/cli.py shortfall` 或 `conflicts` |

## 03.02　从胜利条件提取候选总战略

逐条读剧本胜利条件，每条可争取的目标写一项 `candidates`：`name`、`success`（可核验的达成条件）、`due`、`source`（胜利条件或规则的出处），可加 `holds`（现由谁控制）。读不到或没启用的条件写进 `unknowns`。只列候选，不排优先级、不激活，优先级和价值由玩家用 `org.cjs goal-edit` 填。

## 03.04　资源需求与可行性

对一个 `goal` 列 `needs`，每项写 `resource`、`required`、`have`，后两者都要带工具来源。`assessment` 取 supportable、strained、unsupportable、unknown。前三种必须写 `depends_on`，说明结论成立的前提。缺数据时取 unknown 并列出 `unknowns`，不凑数。

## 03.06　战略组合比较

至少两个 `portfolios`，每个写 `id`、`goals`、`deferred`、`main_effort`、`risks`、`review_when`。两个组合的 `goals` 和 `main_effort` 完全相同视为同一个组合。`compare` 按判据逐项对比，引用各自的可行性答复。`recommend` 指向其中一个 id。强制目标（mandatory）不能出现在任何组合的 `deferred` 里。

## 03.09　方向划分建议

每个建议方向写 `name`、`goals`、`zone`、`axis`、`forces`（引用请求里的兵力字段）、`supply_source`、`flanks`。没归入任何方向的兵力写进 `unassigned`。只提建议，责任区和关联由玩家在方向台画定后才生效。

## 03.11　方向重组提案

`op` 取 split、merge、retire，`targets` 列涉及的方向，`reason` 说明为什么。`impact` 必须逐项写全五栏：`tasks`（每项 `id` 和 `rule`，取 inherit、merge、reassign、release、keep）、`assets`、`l3`、`reservations`、`rejected_requests`。`unaffected` 列出不需要重算 L3 的方向。玩家同意后用 `node H/directions/org.cjs reorg` 执行，工具会给出实际的迁移表，以工具输出为准。

## 03.21　战损、增援和战术结果对 L3 的影响

`events` 列触发事件，`effects` 逐条写 `on`（受影响的里程碑、保留量或假设）、`change`、`evidence`。`verdict` 取 keep、revise、escalate。revise 必须写 `changed_choice`，说明哪项选择因此改变；说不出来就取 keep。escalate 按 ocs-strategy 的上报七项写 `escalate`。里程碑达成或落空用 `org.cjs milestone` 登记，不在答复里宣布。

## 03.23　局部复评与全局配比的冲突裁决

`conflict` 写涉及的方向和资源。至少两个 `options`，每个写 `id`、`give`（谁给谁多少）、`keeps`、`breaks`，`give` 相同的视为同一选项。`choice` 指向其中一个。`floor_check` 引用核对最低保留量的工具输出。`decider` 写该由谁裁决：只在本方向内调整为 L3，动到别的方向或共享账户为 ORG，改变激活组合为 L4。不是 L3 时必须附 `escalate`，本层不直接改别的方向。
