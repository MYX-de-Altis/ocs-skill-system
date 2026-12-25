# 进度监督与控制权回收

对应 TODO 模块 08。执行层连续办理一项任务时，由这里判断它是否还在授权范围内、是否在推进、前提是否还成立，并在需要时把执行权收回到合适的一层。本目录的工具只读输入、给出结论，不保存状态、不调用模型、不读写存档；状态机在 [调度器](../loop/scheduler.py)。Python 3.6 以上，结构校验用 jsonschema（没有时只查必填项，结果里 `full` 为假）。

```powershell
$sup = 'ocs-decision-harness/supervise/cli.py'
python -B $sup validate ocs-decision-harness/supervise/examples/bridge.delegation.json
python -B $sup oversee 输入.json          # 也可从标准输入读
python -B $sup budget 输入.json           # 另有 metrics scope protect premises stops deviation stall
python -B $sup contingency 输入.json
python -B $sup level 输入.json
python -B $sup dedup 输入.json
python -B $sup status run.sqlite
python -B $sup takeover run.sqlite 请求.json
python -B ocs-decision-harness/supervise/test_supervise.py
python -B ocs-decision-harness/loop/test_loop.py
```

出错时退出码为 1，原因写到标准错误。`--stops 表.json`、`--authority 表.json` 可换用别的数据表。

## 文件

| 文件 | 内容 | TODO |
|---|---|---|
| [delegation.schema.json](delegation.schema.json) | 执行委托的结构 | 08.01–08.05、08.07 |
| [stop_events.json](stop_events.json) | 中止事件公共表 | 08.06 |
| [metrics.json](metrics.json) | 进度指标的方向、来源和命名建议 | 08.07 |
| [authority.json](authority.json) | 哪类约束由谁改 | 08.16 |
| [status.schema.json](status.schema.json) | 监督结论和状态回报的格式 | 08.14 |
| [cond.py](cond.py) | 条件求值，三值 | |
| [delegation.py](delegation.py) | 委托校验、批次解析 | 08.01、08.02 |
| [detect.py](detect.py) | 范围、保护、额度、前提、中止事件、偏差、停滞 | 08.03–08.11 |
| [recover.py](recover.py) | 有效预案、最小裁决层、失败委托去重 | 08.15–08.17 |
| [oversee.py](oversee.py) | 汇总成一条结论 | 08.12、08.14 |
| [examples/](examples) | 过桥任务的委托和一次执行后的输入 | |

## 委托

一份委托写明这项任务可以连续办到哪里为止。样例见 [bridge.delegation.json](examples/bridge.delegation.json)，取自主循环讨论稿的过桥例子。

| 字段 | 含义 |
|---|---|
| item、level、issuer | 事项、制定层（收回后先回到这里）、下达任务的上级计划键 |
| assets | 授权清单。批次里出现清单外的单位即越权 |
| limits | 额度。`max` 上限，`reserve` 最低预留。用量缺省读回执 `spent` 的累计，也可用 `source` 指到一个事实 |
| protect | 保护条件。`keep` 是必须一直成立的条件，`forbid` 列出不得动用的单位、动作、区域 |
| scope | 连续执行范围：允许的动作名、区域、最多几批。`fields` 是批次的字段映射，换执行器时只改这里 |
| stops | 用公共表里的哪些中止事件，以及本委托自带的事件 |
| progress、stall | 进度指标，以及连续几次没有进展算停滞 |
| expect | 执行后的预计状态。`covered_by` 指向已备好的预案 |
| premises、plans | 成立的前提，以及制定时依据的上级计划版本 |
| contingencies | 随委托一并核定的预案，各带一个可直接执行的批次 |
| objective、window | 目标和行动窗口。判据只用来“满足即停手”，正式验收归验收模块 |

条件写成数据：`{"fact":"route","op":"eq","value":"open"}`，可用 `all`、`any`、`not` 组合，也可读指标（`metric`）、监督输入里的路径（`path`）和回执事件号（`event`）。结果三值：成立、不成立、证据不足。事实缺失或为 null 是证据不足，不当作成立。

单位号、动作名、事实名都由执行器和感知给出，本目录不解释它们的含义，也不含任何模组的规则数值。

**数据来源与更新**　委托由制定任务的那一层随批次提交，经核算后生效，换委托即换版本（`id`）。三张公共表各有 `version`、`source` 和 `update` 字段说明出处和改法。中止事件里的信号类条目是约定名，感知或执行器在回执 facts 里以 `signal:<名>` 给出；目前还没有组件产生这些信号。

## 连续执行的规则

- **可以继续**：有待执行的批次，动作和区域在 scope 内，只动用清单内的资产，不触碰保护条件，额度够且留得下预留，前提成立，没有中止事件，在行动窗口内。
- **换预案继续**：执行后停在未知分支或出现偏差，而委托里有一份被触发、条件成立、没用过、没失败过、仍在各项边界内的预案，调度器直接改用它，不调用模型。
- **停下**：其余情况。按下表分成四类。
- **退出**：事项完成、过窗、被放弃，或换了新委托。执行次数从最近一次接收委托算起，用量按事项累计。

| 结论 | 含义 | 调度器怎么做 |
|---|---|---|
| continue | 在范围内，或可改用预案 | 交执行器 |
| wait | 等一个已知条件，如对手的选择、上级计划重发、缺的事实 | 事项挂起，条件变化后恢复，再过一次检查 |
| takeover | 执行权收回到制定委托的那一层，或玩家 | 撤下批次，带着结论调本层模型；交玩家时发 WAIT |
| escalate | 要改的约束不归本层 | 按上报的同一条路送到有权改它的最低一层，中间各层不逐级问 |
| blocked | 无法继续也没有可等的条件，如监督工具出错、所依据的计划不存在 | 事项阻塞，节点末登记结局 |

多项发现并存时取最重的一类，顺序是 blocked、wait、escalate、takeover。被等待压住的收回类发现列在 `deferred`，恢复后已执行过的那一批不会原样再执行。收回和上报都不扣调用预算。规则要求对手作的选择只等待，不由本方任何层级代答。

## 样例

输入是调度器在三个时点给的同一种对象，`phase` 取 accept、before、after。[after-airstrike.input.json](examples/after-airstrike.input.json) 是空袭之后守军还在的情形（把 delegation 换成样例委托后运行）：

```json
{"status": "continue",
 "marks": ["stop:unknown_branch", "deviation:metric:blockers"],
 "switch": {"contingency": "ground", "batch": [{"action": "attack", "units": ["kg-1"], "to": "B20.25", "cost": {"SP": 1}}]},
 "budget": [{"id": "air_sorties", "used": 1, "max": 1, "remaining": 0, "state": "exhausted"}, "…"],
 "metrics": {"route_open": "blocked", "blockers": 1}}
```

同一输入把 `ground_path` 改成 `blocked`，预案不可用，结论为 `{"status":"takeover","to":"self"}`。把 `sp_reserve` 改成 1，保护条件被破坏，结论为 `{"status":"escalate","to":"L2:1","request":{…七项…}}`。

异常用例：委托不合格时，accept 返回 takeover 并列出问题，before 和 after 返回 blocked；`phase` 不对、输入不是 JSON 时命令失败。读不到保护条件或前提所需的事实时返回 wait 并写明等哪些事实，不放行。

## 接进调度器

在 game.json 的 tools 里登记 `"supervise": ["python","-B","supervise/cli.py","oversee"]`，或在本进程登记函数 `oversee.oversee`。没有登记、或事项没有委托时，调度器的行为与原来相同。玩家接管和状态回报不依赖这个工具，见 [loop/README.md](../loop/README.md) 的“委托、监督与接管”。

联调测试在 [loop/test_loop.py](../loop/test_loop.py) 的 `SuperviseTest` 和 `ControlTest`：预案接续不调模型、收回后挡下原样重提、保护条件被破坏时上报且不扣预算、停滞先收回再上报、对手待决时等待、执行前信号撤回结论、玩家在模型调用中和执行中接管、单事项接管、口令。

## 目前的边界

- 指标、前提、信号用到的事实要由感知或执行器写进调度器的 facts。目前没有组件产生这些事实，测试里是手填的。
- 额度的用量来自回执的 `spent` 或事实。turn.py 的回执还不带 `spent`。
- 批次解析按字段映射读动作名、单位、区域和费用。映射不到的内容监督看不见，不能代替执行器自己的合法性检查。
- 目标判据成立只会让执行停手并交回本层，任务是否算成功由验收模块判定。
- 事项完成后的监督结论只记录指标，不再处置。
- 等待结束后直接回到本层重新决定，不会重新评估等待前被压住的预案。
