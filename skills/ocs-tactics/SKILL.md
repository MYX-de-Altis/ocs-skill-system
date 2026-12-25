---
name: ocs-tactics
description: OCS L1、L0 战术选案、动作概率、地图路径、补给、VASSAL 参数执行与回放核验。适用于具体战术目标和正式落子审批。
---

# 从目标到一次有界行动

有 VSAV 时默认按 [脚本流程](../ocs-play/references/vsav.md) 直接从该档推演，不开 VASSAL GUI。同游戏版本不一致时按脚本的本机候选顺序回退。试走采用独立 trial 目录，正式提交采用下面的审批流程。

**分段核验。** 多个确定性移动合为一份 tasks。优先提交完整路径。空地且没有有效 EZOC 限制时继续，免受该限制的单位可以进入有 EZOC 的空格。空中仅经过巡逻区且该航段无需判定时继续。涉及其他算子、补给支付、有效拦截、投骰、信息不足或交接时才结束分段。CONTINUE 保留并追加原草案。CHECKPOINT 有 remaining 时先将前段 order.tasks 单独带 `--finish` 交回原指令，发布成功后按新盘面重新判断余项。REVIEW 停在未确认处。脚本从未发布的草案生成一次完整 VSAV/VLOG，不重跑已验证批次。

先读同级 ocs-play/SKILL.md，沿用 S、H、R。明确当前行动方和待决权。按 H/vassal/P0.md 核实区域覆盖。默认 sector.json 只覆盖 B20.25 桥头及邻接走廊，未覆盖的格、天气、编队和例外不能据此裁定。局部无路不能推断全图无路。

1. 用 P tool R context 按需核对 read_point、规则条文、约束、预算、窗口和目标。WAIT 只取有权方答复，BLOCKED 或 context_error 先处理缺口。正式 L0 需已有 M0 与当前 VSAV 绑定。父项中的 memory 字段指向真实记录，禁止捏造。
2. 优先用 P tool R analysis.evaluate 或 P tool R field 读取局部数据。底层只读参考用 `python -B H/vassal/turn.py probability QUERY.json` 比较攻击、绕行、保留和停止。参数见 H/analysis_tools/README.md。对手未知选择作为分支列出。用 `python -B H/vassal/turn.py --module MOD field VSAV QUERY.json --profile SECTOR` 读取 next、unit、hex、route、supply。核对燃油、阶段起点、堆叠及保留额。
3. L1 和 L0 均用 P send R REPLY.json。L1 按 ocs-strategy 模板提交 proposal、evidence 和 children。每个子项生成一个 L0 决策，标明 sop、topics、watch、assets、memory。执行值未明时先分派首个必要步骤。超额先向 L2:回合数 上报。choice 和 resume 交给 [ocs-response](../ocs-response/SKILL.md)。
4. L0 提交 `{"id":"ID","proposal":{"objective":"压制","success":"DG 并保留攻桥费用","deadline":"T1/7"},"evidence":["依据"],"tasks":[{"op":"hip_shoot","units":["Ju1"],"spotter":"ID162","target":"B20.25"}]}`。样例别名须以区域事实核实。正式 tasks 仅包含参数，无指定骰、测试、原生菜单、任意代码或另一方授权。结构通过只表示可供审查。
5. 若有新缺口，用 ocs-strategy 的 wait 或 escalate 格式。相同事件只用一次。L0 需要修改 L1 方案时说明受威胁的实际 L2 计划和局部替代，切勿重复下发已经尝试的批次。

## 正式批次

仅对 execute 且批准范围内使用。全部路径使用绝对路径。运行 `P preview R`。若 order 被分页，先用 P tool R preview --offset N 核对余页。向玩家展示 ticket 中行动、阵营、来源、阶段、资源、风险、可能的正式骰和输出位置。若已有明确覆盖本次批次的授权，记录出处。否则使用宿主审批并等待玩家。收到授权后，带原参数运行 `P commit R --token TOKEN --source "实际授权消息引用"`。令牌只绑定参数，不能证明同意。

成功核对 MATCH、pending、VSAV、VLOG、阶段和下一指令。待决后使用新 VSAV 和相邻 checkpoint.json。已支付和原骰不得重做。返回不确定、原生阶段不符、输入变动或中断时，停在该目录核对原请求与日志，禁止换目录重发。公开交接只提供授权范围内的 VSAV、VLOG 和 handoff。执行成功后仍按实际目标判据验收，压制成功不代表占领桥头。

## 规划模板和工具

L2 分解、分级、资源分配，L1 分解、备选、降级退出、协同取舍，L0 条件分支，按 [templates.md](templates.md) 的模板 03.25–03.44 写 proposal，示例和反例在 examples/。概率、成本和可用量只引用工具输出，不自行估算或宣布核算结论。

- 任务级成功概率和成本：`python -B H/analysis_tools/task_estimate.py QUERY.json`。成功判据由你明写，事件战果不等于目标达成。
- 计划、依赖、资源和权限：`python -B H/planning/cli.py 工具名 IN.json`，常用 deps、summary、conflicts、shortfall、candidates、sequence、downstream、impact，说明见 H/planning/README.md。
- 缺资源先跑 shortfall，按它给出的 decider 上报一次，escalate 里带结构化的 ask。同一申请被驳回后没有新事实或新证据不再提。
- 交回前用 `python -B H/planning/cli.py template IN.json` 自查。

## 正式批次

仅对 execute 且批准范围内使用。全部路径使用绝对路径。运行 `P preview R`。若 order 被分页，先用 P tool R preview --offset N 核对余页。向玩家展示 ticket 中行动、阵营、来源、阶段、资源、风险、可能的正式骰和输出位置。若已有明确覆盖本次批次的授权，记录出处。否则使用宿主审批并等待玩家。收到授权后，带原参数运行 `P commit R --token TOKEN --source "实际授权消息引用"`。令牌只绑定参数，不能证明同意。

成功核对 MATCH、pending、VSAV、VLOG、阶段和下一指令。待决后使用新 VSAV 和相邻 checkpoint.json。已支付和原骰不得重做。返回不确定、原生阶段不符、输入变动或中断时，停在该目录核对原请求与日志，禁止换目录重发。公开交接只提供授权范围内的 VSAV、VLOG 和 handoff。执行成功后仍按实际目标判据验收，压制成功不代表占领桥头。
