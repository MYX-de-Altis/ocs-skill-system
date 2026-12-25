# OCS 主循环调度器与决策账

## 语义缓存和宿主复核

精确账先处理权限、已有结论和预算。只有本来就要发出的 MODEL 指令才可能带一条 `cache_review`。不额外启动模型。候选来自本库同层最近 256 条仍为 decided 的问题，只考虑已保存目标、短方案和向量的记录。历史库可直接续用，旧记录不会自动补向量。待决选择和方向台联合 L3 跳过。模型提案必须是含 objective 的对象，最多 1600 字符的紧凑 JSON。

默认读取事项 objective 或 goal。计划可在 facts 提供 `objective:L2:1` 等目标，或在初始化配置中提供 `"semantic_cache":{"enabled":true,"threshold":0.82,"subjects":{"L2":"夺取 B20.25 桥头堡"},"rules_version":"本局规则集版本"}`。subjects 优先查焦点 ID 再查层级。把 enabled 设为 false 可关闭。缺少明确目标时保持原流程。

默认使用本地 Qwen3，未显式设置阈值时使用 0.77，匹配失败或服务不可用时的行为见 [本地向量服务](../embedding/README.md)。只有服务不可用且无缓存向量时，auto 才降级为概念词表。已有离线句向量的对局可以额外配置 `"space":"本地向量模型及版本","embeddings":{"任务原文一":[0.6,0.8],"任务原文二":[0.61,0.79]}`。向量须等维、非零，最多 4096 维。未提供向量的文本使用配置的后端，空间之间不互比。游戏、阵营、分支、模组、剧本、权限、决策类型、数值、已识别的主要动作和城市、否定标记等不同的记录不参与匹配。

宿主必须检查当前证据、规则、资源、位置、目标及截止时间。输入带候选时，正常提交需附 `"cache_review":{"token":"本次指令中的 token","verdict":"reuse","reason":"本次核对结论"}`，不另行提问。只允许指令 allowed 所列选择。

- reuse 沿用 proposal。发生状态差异或处于 L0 时禁用。
- revise 在 cache_review 内加 patch，按顶层字段覆盖旧 proposal，必须有实际变化。完整核对嵌套字段。
- reject 在回报顶层提供全新 proposal。无法确认时可走原 wait 或 escalate 流程，无需附复核。
- 复核只处理 proposal。检查、审批、重新给出的子任务、执行参数和证据仍按原协议处理。永不从语义缓存填入旧 batch。模型判断与最终批准分开记账。
用 `ocs.py review R` 查看候选数与各类模型判断次数。计数不代表实际节省的 token。

对应 [主循环讨论稿](../main-loop-design.md) 的两个部件。调度器每次给出一条指令，外部做完把结果报回，再取下一条。它不调用模型、不读写存档、不掷骰。决策账记录每个问题的每次尝试，回答“有没有新依据再调一次模型”。两者共用一个 SQLite 文件，一方一个文件。Python 3.6 以上，无第三方依赖。

## 运行

```powershell
$cli = 'ocs-decision-harness/loop/cli.py'
python -B $cli init tmp/run.sqlite game.json
python -B $cli next tmp/run.sqlite
python -B $cli report tmp/run.sqlite result.json
python -B $cli status tmp/run.sqlite
python -B $cli journal tmp/run.sqlite --last 10
python -B $cli ledger tmp/run.sqlite
python -B $cli ledger tmp/run.sqlite --key 问题键
python -B $cli receipt tmp/ocs-demo
python -B ocs-decision-harness/loop/test_loop.py -v
python -B ocs-decision-harness/loop/test_wire.py -v
```

`next` 在结果报回之前重复调用，返回同一条指令。换会话、进程崩溃后从同一条接着做。`report` 的 `id` 必须等于当前指令的 `id`。

game.json 的字段：

| 字段 | 含义 |
|---|---|
| game、side、sides | 对局名、本方、双方名称。必填 |
| permission | execute 表示可交执行器落子，plan_only 表示只出方案，由玩家动手。默认 plan_only |
| delegated | 本方哪些规则选择可交模型决定，默认全部。只在 execute 下生效 |
| defaults | 本方选择的保守缺省，如 `{"loss":"..."}`。模型没有新依据可用时采用 |
| authors | 各层计划由谁确定。默认 L4 和方向协调归玩家，L3 以下归模型 |
| directions | 现有方向的编号。每个方向需要一份 L3 |
| budget | 每个问题的调用预算，如 `{"default":3,"L1":5}`。默认 3，即首次加两次有依据的修订 |
| clock、snapshot、pending、facts | 起点时点、盘面指纹、未决事项和已知事实 |
| stop | 授权终点 `{"turn":2,"sop":17}`，做完该节点后停 |
| tools | 调度器自己调用的核算工具，如 `{"check:L1":["python","check.py"],"receipt":["python","verify.py"]}`。见“谁来核算” |
| trust | 允许不经核算直接采纳的层级，如 `["L2"]`。决策账里记为 unverified |
| auth | `{"player":"口令的 SHA-256"}`。配置后，发给玩家的指令只接受带 token 的答复 |
| sop | 时序表路径。默认用 [OCS 4.3 标准 34 节点](../memory-design/sop.csv) |

## 接记忆库和方向台

[wire.py](wire.py) 负责接线。方向台是 L4、方向和 L3 的来源，记忆库是盘面、待决和各层记录的来源，同步方向固定为 方向台 → 记忆库 → 调度器。需要 node 和记忆库的依赖；找不到 node 时设置环境变量 OCS_NODE。

```powershell
python -B $cli link tmp/run.sqlite --memory $game --plan plan.json --turn 1
python -B $cli step tmp/run.sqlite
python -B $cli l3 tmp/run.sqlite reply.json
python -B $cli board tmp/run.sqlite plan-edited.json
python -B $cli executed tmp/run.sqlite tmp/ocs-demo
```

| 命令 | 作用 |
|---|---|
| link | 用记忆库的对局、阵营、阶段、先手、盘面指纹和待决建立对局，并把方向台的 L4 和方向写进记忆库。`--config` 可补其余配置。`--trial` 用于样例或试算库，只出方案。`--no-native` 在模组回合轨不可靠或不存在时关闭原生阶段比对 |
| step | 代替 `next`。起点校验和状态同步由它直接完成，返回下一条需要外部动手的指令。MODEL 指令附带备料目录，里面有记忆库组装的 context.json，L3 另有方向台的 request.json |
| l3 | 提交模型的 L3 答复。调度器调用方向台校验，通过则生成带 L3 的新方案并写进记忆库，不通过则把校验错误作为反例记入决策账。同一份答复在依据未变时不会第二次送方向台 |
| board | 玩家在方向台改过方案后接入新文件。依据变了的方向会重新划定，其余保持 |
| executed | 执行器是 turn.py 时使用。调度器从批次目录读回执并逐项核对，入账后再把批次同步进记忆库 |

- **L4 和方向以方向台为准**：方案里有激活的 L4 即视为 L4 已定，没有缺项即视为方向已定。玩家改动后版本加一，作为下级重算的依据。
- **L3 整轮是一个问题**：方向台一份请求覆盖全部方向，决策账里只记一个问题。同一个校验错误不能换一个方向再问一遍。
- **方向台 → 记忆库**：L4 写成 grand 记录，方向写成 direction 记录，L3 写成编号为 `S-方向号` 的 strategy 记录，角色、配比、支点、侧翼、补给写进说明。没有 L3 的方向状态为 draft。内容没变不出新版本。方向台上已删除而记忆库里仍有效的方向只列出，不自动撤销。
- **起点校验**：记忆库报告的缺项（没有绑定存档、批次文件变动、先手或阶段待核）和阶段不一致都会让校验不通过并停止。方向台方案取自另一份存档时只给提醒。
- **执行回执**：批次结束时模组回合轨所在的节点必须等于调度器的预期，否则按结果未确认处理。推进阶段由 ADVANCE 单独完成，不要和行动混在一个批次里。

## 不绑定模组

时钟由调度器自己按时序表推进，不读模组的回合轨。本机查看的 14 个 OCS 模组里只有 Case Blue & GBII 6.22 定义了回合轨，另外 13 个没有。有原生回合轨时，由执行器在 ADVANCE 时同步并校验；没有时只记调度器时钟。同时回合、剧本变体换一张时序表即可，表里只要求 sop、segment、turn_owner、segment_actor 四列。

## 指令

| kind | 谁来做 | 报回什么 |
|---|---|---|
| VALIDATE | 工具 | status 为 ok 才继续。起点、对手回档和恢复之后都会出现 |
| SURVEY | 工具 | 每个节点一次。报回 items、pending、facts、invalidate |
| WAIT | 玩家或对手 | choice 为 plan 时报 publish，为 segment 时报 returned 和新盘面，为 confirm 时报 approve，为 ruling 时报 decision 和 text，其余报 decision。可带 grant 追加预算，proceed 表示同意放弃 |
| MODEL | 模型 | candidate、proposal，行动另带 batch 或 done。也可报 escalate 或 wait。不接受 check、facts、events、plans |
| TOOL | 工具 | 事项注明 needs 为 tool 时出现 |
| EXECUTE | 执行器，plan_only 时为玩家 | 回执，见下节 |
| RECOVER | 执行器 | 上一批结果未确认时出现。核原批次和原骰后给回执 |
| CLOSE | 工具 | 节点末核对。resolve 给未完成事项的结局，status 为 ok 才推进 |
| ADVANCE | 执行器 | 回执。时点与时序不符时冻结 |
| SETTLE | 工具 | 游戏回合末。final 表示终局，continue 表示玩家已授权继续 |
| STOP | 玩家 | 报 continue 为 true 可继续，可同时给新的 stop |

MODEL 指令带有 level、profile、focus，可直接作为 [记忆管理器](../memory/README.md) `context` 命令的参数。指令里的 grounds、changed、new_evidence 说明这次调用凭什么成立，应一并交给模型。

事项（items）由 SURVEY 或其他结果报入：`{"id":"bridge","kind":"task","level":"L1","sop":[7,8],"watch":["route","air"],"chain":false}`。sop 是可办理的节点窗口，过窗未完成记为 expired。watch 是与该决定有关的事实名，只有这些事实的值变化才算新依据。chain 为真表示它卡在正在结算的行动上，无解时冻结推进并交玩家。

结果里出现该类指令不接受的字段会被整条拒收。计划状态和已授权批次不能由报回方直接写入。

## 谁来核算

模型只交提案，核算结论由调度器自己取得，来源记在决策账每次尝试的 note 里。

| 来源 | 条件 | 记为 |
|---|---|---|
| 核算工具 | 本进程登记，或配置 tools 里的 `check:层级`、`check:*`。调度器把指令和提案从标准输入交给它，读回 `{"ok":true}` 或 `{"ok":false,"defects":[...]}` | `tool:...` |
| 决策账 | 同一候选在相同事实下已被否决，或执行器在同一盘面上已拒绝过同一批次。不再送核算，也不算新反例 | `ledger` |
| 玩家 | 该层没有核算工具。调度器发出 choice 为 confirm 的 WAIT，玩家报 approve，否决时给 defects | `player` |
| 免核 | 层级列在 trust 里 | `unverified:trusted-level` |

报回方是谁，命令行本身无法鉴别。配置 auth 后，发给玩家的指令要带口令才接受；口令不进日志。

## 上报与答复

模型上报必须写全七项：event、evidence、threatens、gap、tried、waiting_cost、needs。调度器取 threatens 里范围最广的一项作为复评对象，只让它失效，其余计划保持原版本。threatens 里出现 player 或对手时转为待裁决事项。同一上报只能提交一次。

- **送到上级**：上级的 MODEL 指令在 escalations 里带上报原文、来源对象、来源层级和当时的候选。
- **必须答复**：上级发布计划时要在 rulings 里逐条答复，decision 取 approve、reject、amend、defer，并写 text。没答全不能发布。
- **送回下级**：答复原文出现在下级下一条 MODEL 指令的 rulings 里，同时作为新依据唤醒它。
- **延期**：defer 须写 wake。下级继续挂起，到条件满足才唤醒。

## 执行器回执

执行器可以是 [vassal/turn.py](../vassal/README.md)，也可以是模型读模组后写的脚本或以后的专用工具。调度器只认回执：

```json
{"id":"当前指令 id", "status":"confirmed",
 "start":"起点指纹", "snapshot":"终点指纹", "batch_sha":"已授权批次的指纹",
 "events":["T1.010"], "pending":null, "facts":{"air":0}, "more":true}
```

status 取 confirmed、unclear、rejected、retry。回执不能自称已核验，verified 字段会被拒收。来源按下面的顺序确定：

1. 登记了 `receipt` 核验器时，调度器把回执交给它，以它的输出为准。turn.py 的核验器只看 source 指向的批次目录，不采信报回的其他字段。
2. 指令的 by 为 player 时，由玩家动手，视为玩家担保。
3. 其余情况发出 choice 为 confirm 的 WAIT，由玩家确认后才入账。

confirmed 还要逐项通过，任何一项不符都冻结并转入 RECOVER：

- start 等于调度器当前的盘面指纹。
- 有终点盘面指纹。
- batch_sha 等于已授权批次内容的指纹，证明执行的是那一批。指纹算法是规范化 JSON 的 SHA-256 前 16 位，turn.py 的批次取请求里的 actions 列表。
- 事件号不重复，也不与已入账的事件重复。
- ADVANCE 的时点等于时序表的下一个节点。

**被拒绝的批次不会再交执行**　rejected 表示没有提交任何改动，不得带不同的终点盘面。调度器撤回决策账里的结论并记下这一批，之后不复用、不接受模型原样再提，缺省答复被拒后也不再用缺省，转交玩家。retry 表示格式修复或重新校验，原批次原样重做，同一批最多两次。

more 为真表示执行到了未知分支，事项仍在进行。pending 报告新的待决事项，first 报告已确定的先手。

## 账与状态同进同退

决策账和调度状态在同一个连接、同一笔事务里提交。取指令、报结果、同步三种操作中任何一步失败，两者一起回滚，内存状态从库里重读。另一个进程改过对局后，旧句柄的写入会被拒绝。方向台的新方案文件和记忆库的写入在这笔事务之外，失败后由下一次同步对齐。

## 决策账

同一问题由 game、side、branch、lineage、item、point 定位。会话、层级、任务编号不在其中，任务改号或方向重组后用 `inherit` 让新沿革继承旧记录。

`ask` 的判定：

| 情形 | 结果 |
|---|---|
| 该问题第一次处理 | 允许，grounds 为 first |
| 相关事实的值变了 | 允许，grounds 为 fact，changed 列出旧值和新值 |
| 有没用过的事件或反例 | 允许，grounds 为 counterexample |
| 有没评估过的候选 | 允许，grounds 为 candidate |
| 以上都没有，或事实回到已评估过的状态 | 拒绝，no_new_basis |
| 有依据但说不出会改变什么 | 拒绝，no_stated_effect |
| 预算用完 | 拒绝，budget。只表示搜索停止，不表示任务不可达 |

相关事实以第一次尝试登记的名称为准，之后多带的字段列在 ignored 里，不算变化。已有合格结论且事实未变时返回 reuse 和 reuse_current，调度器直接复用。`wait` 必须写明唤醒条件，可按事实名、事件号（末尾 `*` 为前缀匹配）或时点。唤醒只恢复可调度状态，再次调用仍要过 `ask`。执行器的恢复和重放不经过决策账。

## 目前的边界

- 除 L3 由方向台校验、turn.py 回执由批次文件核对外，其他层还没有核算工具，提案要由玩家确认或列入 trust。
- SURVEY、CLOSE、VALIDATE 的结果仍按报回的内容采用。合法事项枚举和依赖索引这些工具还不存在。
- invalidate 由报回方给出。没有给出时，一次执行不会让任何计划失效。
- 一个文件只管一方。两方都由本机代管时各开一个文件，交接经 WAIT 完成。
- 记忆库只能同步 turn.py 的已发布批次，本身也只支持 GBII 加 Case Blue 的 Axis 和 Allied。用其他执行器或其他游戏时，调度器和决策账照常工作，记忆库那一段接不上。
- 尚无 L3 的草案方向，记忆库按方向取不出输入，备料时改用全局视角的输入。
- L2 以下的计划发布后还不会自动写成记忆库记录，由调用方用记忆库的补丁命令写入。
