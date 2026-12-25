---
name: ocs-strategy
description: 制定或局部复核 OCS 总战略、动态战略方向、阶段战略、回合目标及跨任务调拨。处理 L4、ORG、L3、L2 和下级上报。
---

# 战略和组织决策

先读同级 ocs-play/SKILL.md 的路径与会话协议。只处理当前 MODEL 指令指定的一层。新问题可初评。旧问题必须能明确指出哪个事实、反例或未评估的实质候选改变哪项选择，核对 question、changed、new_evidence、remaining 和历史。单纯换表述、改任务号或版本变动没有资格重新评估。复用仍有效的结论，避免用新 ID 重提同一被拒申请。

用 P tool R context 按需读取 M5 规则与约束、上级承诺、当前可见局面和增援。缺失时先用 P tool R 的 facts、plan、intent、recall、rules 和 note 补齐，禁止猜测。无战役档的示例只使用冻结假设。只提交决策和可核对的简短依据。

| 层级 | 决策职责 |
|---|---|
| L4 | 按胜利条件整理目标组合、优先顺序、激活和暂停条件。仅在玩家已委托时修改。 |
| ORG | 依据兵力、可机动轴线、补给和增援划分方向。与 L4 多对多关联。拆并保留任务沿革、已付款和预留。未接方向台时在 proposal.directions 写非空且唯一的方向 ID 列表，拆并附任务与资产交接表。外接方向台由玩家提供实际修订。 |
| L3 | 每个有效方向恰好一个阶段目标。写明时间跨度、必要里程碑、主从关系、资源底线和替代。带方向台请求时阅读 H/directions/L3.md 与 request.json，以 `P l3 R REPLY.json --id ID` 提交整轮结果。 |
| L2 | 对应本回合可验证的状态，安排窗口、优先级、共享资产上限和保留量。已核准的调拨只改受影响任务。新任务才分配新 ID。 |

普通 P send R REPLY.json 格式示例，替换所有示意字段。

```json
{"id":"ID","proposal":{"objective":"移动结束前打通桥头","success":"指定后续单位有合法通路且有足够 MP","deadline":"T1/7","guard_t":4},"evidence":["检查点或情境事实"],"children":[{"id":"T1-bridge","objective":"压制守军并检查后续通路","sop":[7,7],"topics":["movement","overrun"],"watch":["air","supply_t"],"priority":10}]}
```

children 仅适用于 L2 和 L1。L2 再审批已有申请时保留原任务，由计划发布事件唤醒。附 proposal 内的批准或拒绝及额度。实际变更另经规则、资产和记忆工具登记。新额度没有到账前禁止动用。

## 规划模板和工具

只有接入方向台才使用 l3.cjs，无方向台时只查局内计划与 planning.*。下列情形按 [templates.md](templates.md) 的对应模板写 proposal，示例和反例在 examples/。数字由工具给出，引用其输出，不自行估算或宣布核算结论。

| 情形 | 模板 | 先运行 |
|---|---|---|
| 从胜利条件整理候选总战略 | 03.02 | 读 context 的规则与胜利条件 |
| 评估资源需求与可行性、比较组合 | 03.04、03.06 | `node H/directions/l3.cjs request`、`python -B H/planning/cli.py summary` |
| 提出方向划分或拆并撤 | 03.09、03.11 | `node H/directions/l3.cjs status PLAN`、P tool R planning.conflicts |
| 判断战损、增援、战术结果对 L3 的影响 | 03.21 | `node H/directions/l3.cjs status PLAN`，只复评它列出的方向 |
| 局部复评与全局配比冲突 | 03.23 | `python -B H/planning/cli.py shortfall` 或 `conflicts` |

L3 答复可加 milestones、done_when、fail_when、void_when、floor，写法见 H/directions/L3.md。L4 状态、玩家硬约束、共享账户、跨方向调拨和重组由玩家或受托的协调职责在外接方向台落实，模型只提建议。交回前用 `python -B H/planning/cli.py template IN.json` 自查。

读取 escalations 中的原申请，比较批准、拒绝、改案和延期的后果，选择有权改变承诺的最小范围。用确切的计划键，避免无谓全球重评。上报示例为 `{"id":"ID","escalate":{"event":"T1.011","evidence":["路线检查号"],"threatens":["L3:center"],"gap":"本回合无法达成必要里程碑","tried":["改道"],"waiting_cost":"错过时间窗","needs":"调整阶段目标期限"}}`。只有玩家能决定的申请使用 ["player"]。缺资料用 `{"id":"ID","wait":{"reason":"待资料","wake":{"facts":["route"]}}}`。已进入待决的选择不得重复申请或重掷。
