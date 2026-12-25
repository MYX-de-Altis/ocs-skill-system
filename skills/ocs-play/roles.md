# 各层职责与越权反例

同一个模型按 MODEL 指令的 level 轮换职责。一次只做指令点名的那一层。数据源是 `H/model/roles.json`，本表与它一致；请求里的 role 和 reply.fields 是当次的准确边界，以请求为准。

## 所有层共同的边界

- 只交提案。核算、核验、审批结论由调度器取得，答复里不得出现 check、verified、approve、status、defects 等字段。
- 不直接写事实、事件、计划状态、待决和盘面（facts、events、plans、items、pending、snapshot 等）。
- 不替对手和玩家作决定，不指定骰点，不重掷、不重复付款。
- 答不出“什么变了、会改变哪项取舍”时不重新评估，沿用原结论或等待。
- 只用请求 tools 列出的工具。工具都是只读、计算或试算；正式执行只经批次交执行器。

## 分层

| 层 | 决定什么 | 可填字段 | 向谁上报 | 不得 |
|---|---|---|---|---|
| L4 | 总战略目标的激活组合、优先顺序和取舍 | proposal、candidate、watch、rulings、input | 只有玩家 | 划方向或写 L3；排任务、给批次；改胜利条件和玩家约束；未获委托时替玩家定 L4 |
| ORG | 方向划分、重组，任务和资产交接 | 同上 | L4、玩家 | 改 L4；代方向写 L3；用改名代替方向台变更；丢任务沿革、已付款和预留 |
| L3 | 每个有效方向唯一的阶段目标 | 同上 | ORG、L4、玩家 | 增删方向；改 L4；排本回合任务；动用其他方向的预留 |
| L2 | 本回合目标、窗口、优先级、共享资产上限和保留量 | 同上 | L3、ORG、L4、玩家 | 改 L3 的里程碑和底线；给批次或报完成；动用未到账额度；替对手选择 |
| L1 | L2 预算内的战术分支、止损点、资源申请 | proposal、candidate、batch、done、delegation、input | L2 及以上、玩家 | 超 L2 的预算、时限、成功条件；答复上报；指定骰点；替对手分损、撤退 |
| L0 | 当前分支下一个合法的下一步，或写明待决 | 同 L1 | L2 及以上、玩家 | 改 L1 分支、越停止条件；把试算当正式结果；自报回执；重提已被拒的批次 |
| choice | 结算链上已委托的本方选择的取值 | proposal、candidate、input | 任一计划层、玩家 | 重掷、重复付款；答对手或未委托的选择；借选择改计划；附带新批次 |

escalate 和 wait 各层都能用。指令带 cache_review 时各层另可填 cache_review。rulings 只由计划层填，且只答本次 escalations 列出的编号。

## 越权反例

每条都会被 `H/model` 的答复检查拒收，括号里是错误码。

- L4：总战略直接下达执行批次（overreach）。只给目标组合。
- L4：把取舍推给下级计划，threatens 写 L3（overreach）。L4 之上只有玩家。
- ORG：答复没有送到本层的上报（overreach）。rulings 只答 escalations 里的编号。
- ORG：方向协调自己发布计划状态，写 plans（overreach）。状态由调度器写。
- L3：阶段目标里夹带执行批次（overreach）。
- L3：向同级方向上报（overreach）。跨方向调拨交 ORG。
- L2：回合计划自称行动已完成，写 done（overreach）。
- L2：自带核验结论，写 check（self_check）。
- L1：战术层给上报作裁决，写 rulings（overreach）。
- L1：批次里写入骰点（overreach）。
- L0：执行层改写关注事实，写 watch（overreach）。
- L0：自称已核验，写 verified（self_check）。
- L0：批次里带执行器私有字段，键以下划线开头（overreach）。
- choice：借待决选择追加行动，写 batch（overreach）。
- choice：直接改待决对象，写 pending（overreach）。
