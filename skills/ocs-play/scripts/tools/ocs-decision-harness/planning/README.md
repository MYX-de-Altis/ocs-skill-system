# 分层任务规划工具（L2、L1、L0 与跨层调度）

一组只读写 JSON 的规划工具，Python 3.6 以上，只用标准库。它们不读存档、不落子、不掷骰、不调用模型，也不改调度库和记忆库。调度器、接线或模型把计划文件交进来，取回结构化结论。L4、方向和 L3 的数据在[方向台](../directions/README.md)，任务级概率在 [analysis_tools](../analysis_tools/README.md)。

```powershell
$env:PYTHONUTF8 = 1
python -B planning/cli.py list
python -B planning/cli.py conflicts in.json      # in.json 为 {"plan": 计划文件内容, "clock": {"turn":1,"sop":7}}
'{"request":{"source":"L1","changes":["l2_commitment"],"threatens":["L3:D1"]}}' | python -B planning/cli.py decide -
python -B planning/test_planning.py -v
```

输入是一个对象，键即参数名。成功返回 0 并打印结果；输入不合规返回 2 并打印 `{"ok":false,"error":"原因"}`。Python 里可 `from planning import plan, deps, resources, index, order, authority, requests, templates`。

## 计划文件 ocs-plan/1

一方、一个游戏回合一份。样例见 [example/plan.json](example/plan.json)，沿用 memory-design 示例里的虚构桥头局面。

| 字段 | 内容 |
|---|---|
| game、side、branch、turn、baseline | 对局、阵营、分支、回合、计划所依据的盘面指纹 |
| sop_nodes | 时序表节点数，默认 34。换时序表时改这里 |
| global | 全局回合计划：title、success、reserve（各账户本回合不动的保留量） |
| objectives | 回合目标（L2）。direction 为方向号，null 表示全局项。class 取 must、should、may。window 是可办理的 SoP 节点区间，deadline 是截止节点和 start 或 end。success 为可核验条件。budget 为各账户额度。milestone 指向 L3 里程碑。carry 为结转策略 |
| tasks | 战术任务（L1）节点。objective、window、needs（账户到数量）、assets（独占资产）、watch（关注的事实名）、ops（动作种类）、status、hold_until、degrade_to、branches（已核准的预案分支） |
| edges | 任务之间的边：after、alt 用 from 和 to；all、any 用 to 和 of；mutex、parallel 用 of |
| accounts | 资源账户：kind、unit、owner（方向号或 null）、stock、consumed、in_transit、expected |
| reservations | 预留：account、holder、granted、paid、released、events（付款事件号）、release_when、protected |
| floors、preauth | 方向最低保留量（来自 L3 的 floor）；跨方向预授权 `{from,to,account,max}` |
| requests、carried、claims、log | 调拨申请与裁决、结转记录、显式资产占用、操作流水 |

**事实来源**　库存和付款以已发布批次与记忆库的预留表为准，计划文件是规划副本；目标、窗口、依赖由 L2、L1 的计划发布写入；最低保留量来自方向台的 L3。**更新方式**　所有操作返回新计划，不改入参，由调用方保存；同一付款或到账事件号重复报入只记一次。**版本约束**　version 必须是 ocs-plan/1，新增字段只增不删。`records` 把目标和任务导出为记忆记录，新增的字段都是 [record.schema.json](../memory-design/record.schema.json) 的可选字段。

## 工具

| 工具 | 输入 | 作用 |
|---|---|---|
| validate、table | plan | 结构与引用校验；全局计划和各方向分项表、分级清单 |
| carry | plan、results、next_turn | 回合末结转。未完成目标按策略结转、交复评或关闭，未付预留全部释放，输出下一回合骨架和待补窗口清单 |
| records | plan | 导出 M2 turn、M1 task 记录 |
| deps | plan、clock | 依赖关系求值。每项任务的状态和原因，每个回合目标是否达成、降级或落空 |
| summary | plan | 各账户库存、已预留、空闲、已消耗、在途、预计到达 |
| reserve、pay、release、transfer、arrive、claim、unclaim | plan 和操作参数 | 预留、付款、释放、调拨、到账、占用和释放资产 |
| conflicts | plan、clock | 资源冲突检测 |
| index、impact、downstream | plan、links、changes 或 action | 依赖反向索引、影响范围判定、行动的下游影响 |
| candidates、sequence | plan、clock、role；actions | 规划层候选行动枚举、行动排序 |
| decide、shortfall、may_auto | request；plan、ask；action、ctx | 权限矩阵、缺口该请示谁、能否自动执行 |
| request、rule | plan、request；plan、id、ruling | 调拨申请与裁决 |
| duplicate、fingerprint | history、new、aliases | 重复上报检测 |
| template | template、reply | 模板答复检查，规格在 [templates.json](templates.json) |
| check | instruction、report、snapshot | 可登记为调度器的 `check:层级` 核算工具，核提案里的 template 或 plan |

### 依赖关系（deps）

任务状态：done、holding（已达成，须保持到 hold_until 节点）、active、ready、standby（替代或降级方案待命）、blocked、waiting_window、expired、excluded（互斥）、unnecessary（原方案已达成）、failed、abandoned、impossible（前置已无法达成且没有可用替代）。样例计划在节点 7 的结果是 T1A done、T1B active、T1C standby、T1E blocked、T2A blocked。把 T1B 改成 failed 后 T1C 变 ready；T1B、T1C 都失败则 T1E、T2A 为 impossible，P1、P2 为 failed。声明 parallel 的任务之间有先后弧或共用独占资产时列在 problems。

### 资源与冲突（summary、conflicts）

口径与记忆库预留表一致：已预留为批准额减已付减已释放，空闲为库存减已预留。样例里 B13.30 库存 3、已预留 3、空闲 0。冲突类型：shortfall（未预留需求超过可用量，晚于任务窗口的到达不计入）、overdrawn、over_budget、reserve_breach、floor_breach、asset。互斥的任务只计需求较大的一项；替代方案不并组，另在 warnings 里提示启用时的缺口。每项冲突给出竞争者。按 class 和 priority 能唯一决定、且让出方不是 must 时给 `auto`，否则给 `decider`：同方向为 L2，跨方向为 ORG，跌破最低保留量为 L3。检测器不执行任何调整。

### 反向索引与影响范围（index、impact）

索引的键是 `fact:`、`asset:`、`account:`、`task:`、`objective:`、`direction:`、`goal:`，`up` 指向它支撑的对象。方向与 L4 的关联由 links 给出，可直接传方向台方案。`impact` 的 changes 接受 facts（带 old、new）、tasks（新状态）、lost_assets、accounts、versions。只有版本号变化、值没变、没有人关注、或只涉及已结束任务的变化列入 ignored。输出：

- `covered`　替代或降级预案接手，不需要模型。
- `items`　需要重开的 L1 事项。recheck 表示先由工具复核前提，reassess 表示交 L1。
- `invalidate`　调度器的计划键。should、may 目标落空到 `L2:回合`；必须完成且对应 L3 里程碑的目标落空，直接到 `L3:方向`。
- `keep`　不受影响、保持原版本的计划键。

调度器的 SURVEY、TOOL、CLOSE 和回执都接受 invalidate，调用方把这里的结果填进去即可，不需要改调度器。

### 权限矩阵与自动执行边界（decide、shortfall、may_auto）

[authority.json](authority.json) 是可替换的数据。影响范围（threatens）说明谁会受波及，裁决权限取要改动的承诺里范围最广的一层，两者分开算。`shortfall` 对一个缺口列出各种补法及各自要改动什么：动用本任务富余的预留为 L1；同方向空闲库存或向同方向任务借为 L2；会跌破 L3 最低保留量、或让对应里程碑的 must 目标落空为 L3；要用别的方向或共享的资源为 ORG，有 preauth 且在额度内时为 L2；标为玩家禁止动用的预留为 player。取破坏承诺最少、层级最低的一项。

`may_auto` 的三种结果：

| mode | 触发 | 之后 |
|---|---|---|
| auto | 对局为 execute、无未决事项、盘面与计划依据一致、在授权终点内、不触及硬约束；任务 ready 或 active 且在窗口内；命中已核准的分支；费用有预留；不超过损耗上限 | 直接执行。`halt_after` 为真时，这一步之后是未知结果，批次到此为止 |
| decide | 没有命中预案、需要取舍、费用没有预留、不在窗口、任务未就绪、超过损耗上限 | 交回模型或有权层重新决策，不执行 |
| stop | 仅出方案、有未决事项、要对手选择、盘面变了、上一批结果未确认、选择未委托、超出授权终点、触及硬约束 | 停下交有权方，原因逐条列出 |

验收步骤：`python -B planning/test_planning.py Authority -v`，其中 test_one_ton_short 是“缺 1T 威胁 L3 但只请 L2”的场景，test_auto_boundary 逐条触发上表的原因。

### 调拨申请与裁决（request、rule）

申请：

```json
{"plan": {}, "request": {"id":"R1", "from":{"level":"L1","task":"T1B"}, "event":"T1.011", "evidence":["route-check-7"],
  "ask":{"account":"B13.30","amount":1}, "alternatives":[{"text":"改走下游渡口","result":"多 3 MP，后续部队到不了"}],
  "damage":"错过移动窗口", "decide_by":{"turn":1,"sop":7}, "facts":{"route":"blocked","supply_t":3}}}
```

成功返回新计划、补全后的申请（decider、impact、options、status=open）和 `escalation`，后者就是调度器 MODEL 结果里的 escalate 对象，另带结构化的 ask。错误样例：`证据不足：evidence 须列出…`、`任务自己的预留还有余额，不需要申请`、`重复申请（no_new_basis，原申请 R1）：…`。

裁决 `{"plan":{}, "id":"R1", "ruling":{"decision":"approve","by":"L2","text":"先保桥头","from":"H2"}}`。decision 取 approve、reject、amend（另给 amount）、defer（另给 wake）。批准时出借方减少和接收方增加在同一次操作里完成，返回 `reply.granted` 和可直接填进调度器 rulings 的 `scheduler_ruling`。错误样例：`越权：从 H2 调拨要改动 l2_commitment，须由 L2 裁决`、`申请 R1 已裁决（approved），不能再次裁决`、`按当前账面，'H9' 不是可用的来源`。

### 重复上报检测（duplicate）

按“谁、威胁什么、要什么”比较，措辞、编号、事件号不计入。有结构化 ask 时换说法不会变成新申请；aliases 把改过号的任务映射回原沿革。同一申请未裁决为 pending，已批准为 already_ruled；被驳回后只有相关事实的值变了（回到已评估过的值不算），或有没用过的证据并写明 effect，才不算重复。没有 ask 时只能按 needs 文字去空白比较，同义改写识别不了。调度器现有的去重按上报全文的指纹，这个工具可在提交 escalate 之前调用。

### 候选与排序（candidates、sequence）、下游影响（downstream）

`candidates` 按依赖状态、窗口、当前环节和行动方筛出可办理的任务与动作种类，非 must 任务另给明确放弃的选项，并列出被排除的及原因。各环节允许的动作种类在 [segments.json](segments.json)，时序表默认用 memory-design/sop.csv，两者都可替换。它不核对移动力、ZOC、堆叠、射程和模组专规，这些列在每个候选的 unverified 里，须由区域工具和执行器核对。

`sequence` 的规则依次为：正在结算的先做；先后和信息依赖必须满足；按可办理的最早节点；窗口先关的先做；会揭晓别人所需信息的先做；可撤回的先于不可撤回的；must 先于 should 先于 may；priority；id。给出 available 时沿顺序扣减，钱不够的非 must 行动顺延，must 行动列入 shortfall。

`downstream` 对一步行动的每个结果分支给出解锁和失效的后续任务、回合目标状态变化和新出现的资源冲突。分支概率只接受 `{"value":…,"source":"tool:…"}`，全部带概率且合计为 1 时另给目标落空的加权概率。

## 尚未覆盖

- 计划文件由调用方保存和传递。调度器和接线还没有在计划发布时自动调用这些工具，也没有把计划写成记忆记录，接法见上文各节。
- 候选枚举只到规划层，不产生规则合法的具体行动。
- 排序不搜索最优解，只按固定规则排。
- 账户只做数量核对，不区分补给的地点可达性和运输能力。
