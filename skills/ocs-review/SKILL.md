---
name: ocs-review
description: 主持 OCS 冻结场景多轮离线推演、战术策略迭代、配对验证与真实对局复盘。适用于无正式落子的自我改进、回合总结和经验检验。
---

# 离线推演与复盘

用户提供 VSAV 作为起点时，按 [VSAV 脚本流程](../ocs-play/references/vsav.md) 选择本地可用引擎，按交接段离线试走与回放。已通过 MATCH 的批次直接读检查点，只有审计请求或出现不一致时才重复回放。不要打开 VASSAL GUI 或将内置桥头场景当作玩家局面。下方 practice.py 只处理已冻结的场景。

读同级 ocs-play/SKILL.md，沿用 S、H、R。正式会话的 R 仅用于复盘。下方 practice.py 命令里的 R 必须替换为新的练习目录。所有试算用独立新目录，模拟骰与正式骰隔离。保持同一宿主会话连续处理返回帧。不得将训练数据写入正式盘面或当成战例事实。

## 宿主多轮决策

`python -B S/practice.py new R` 使用内置桥头案例，或加 `--case CASE` 指定有 scenario.json 和 freeze.json 的兼容案例。读 H/MODEL.md 的评分约定。按返回的 frame 打开 request.json 和 template.json，将回复另存 R 内文件，保留 token 和 kind。`python -B S/practice.py submit R REPLY.json` 校验评分、更新搜索树并输出下一帧。续接用 `python -B S/practice.py status R`。

* strategy 依据当前观测给所有目标的达成概率和依据，从入围目标选择本轮焦点。保持条件和期限单独核对。
* tactics 为每个状态的合法候选给出 mass，逐状态合计 1。逐结果给条件帮助率 help 和简短理由。引擎计算骰权、资源惩罚及后续价值，不再重复乘概率。
* observe 仅在明确离线自动推演时用 `python -B S/practice.py sample R TOKEN --seed 42` 生成假设结果，自动回到 strategy。若使用给定情境则按模板写 outcome 和 evidence。不得重采不满意的结果。需要真实观察、未授权决定或对方分损时暂停。
* hold 或到达玩家终点时读 policy.json 和 index.html，给出目标进展、消耗、仍未解决的选择与反例。一次最多处理 40 帧。遇到相同 token 的重复错误先停。

## 策略实验

用户要求自我迭代时运行 `python -B S/practice.py train EXP --seed 42 --rounds 160 --holdout 100`。工具在允许的状态和行动中按 UCB 探索，用独立种子做同组对照。默认只优化压制桥头的布尔指标 dg，扣 T、时间、出动和防空受损的情境成本。对方分损处停止，未评价最终胜负。首轮基线为每次选第一个可行动作。自定义情境需指定 `--case CASE --goal GOAL --target BOOL_FIELD --limit 3`。

读 experiment.json 比较达成率、平均收益、配对差与误差，查看 pairs.json 的失败路径。若 accepted 并且用户要求继续迭代，可用另一个新目录、新 seed 和 `--prior EXP/experiment.json` 进行下一轮。保留失败试验，不反复换种子直到通过。默认一轮，自动迭代请求默认最多三轮，未改善、证据不足或预算耗尽即停止。训练只产生候选策略表，不改模型权重、技能、规则和实局授权。

## 真实复盘

`P tool R review` 读取本阵营账。区分动作发布、回放一致、规则合法、阶段目标满足和持续保持。列出计划与实际差、未决、偏差来源、影响层级、下次唤醒事件。一次坏骰不能否定方案。经验写到独立复盘文件，标明情境、事件引用、适用边界、反例和待检验的修改。下局只取适用且经验证的建议。

## 主循环对局的复盘

对局由调度器（H/loop）推进时，用 H/review 的工具，命令和字段见 H/review/README.md。统计对调度器库和记忆库只读，结果只用于复盘，不写回对局，不作为当前决定的输入。

1. 取数：`python -B H/review/cli.py --out R/stats.json stats R/run/loop.sqlite --memory R/memory.sqlite`。无记忆库时省去 --memory 参数。有运行计量或结果文件时加 `--usage`、`--outcomes`。先读各段的 missing，缺的数据照实写缺，不估算、不补数。
2. 失败归因：对未达成或代价明显超出预计的目标，读 H/review/templates/attribution.md。先冻结决定当时可见的盘面、情报、预算和备选，再看结果。原因分 planning、intel、execution、random 四类，每条同时引用决定当时的依据和事后的对照，随机结果给事前概率。只有一个样本时不得只判规划错误。分不清的写进 undetermined。
3. 资产配置：读 H/review/templates/assets.md。归属只认管理记录，不从地图位置推断。判闲置、浪费或错配时，必须给出当时已可见的依据和当时可行的替代用法。只评本方资产。
4. 经验提取：读 H/review/templates/lesson.md。写成“在什么情况下倾向怎么做”，标明适用范围（通用、某游戏、某剧本）、适用前提、依赖的条款、边界、反例和样本引用。只能以 candidate 入库；至少两个支持样本且多于反例，才由玩家修订为 verified。随机结果占主因的那一次不作样本。
5. 每份答复先过检查再采用：`python -B H/review/cli.py check attribution|assets|lesson 答复.json --run R/run/loop.sqlite`。检查只看证据是否齐全，不替你判断结论。不通过就补证据或改为未能判定，不改写引用去凑。
6. 入库与修订：`python -B H/review/cli.py lesson LESSONS.sqlite add|evidence|revise|conflict|overrule ... --by 谁 --reason 理由`。样本只能追加，旧版本保留。两条经验相反时登记 conflict，由玩家裁决。与规则条文或裁定冲突的用 overrule 标为失效。

下局取经验用 `lesson LESSONS.sqlite search 情境.json`，情境里写清游戏、剧本、规则集版本、层级、标签、本局事实和当前时点。结果只是建议：与正式规则、玩家裁定、剧本规定、本局事实或长期指令不一致时一律以后者为准，并把这条经验报回复盘。不得用经验改规则结论、库存、盘面事实或已授权的批次。

快速统计用 P tool R stats，按需指定 only。独立包从解压根目录运行 python -B -m unittest test_system test_v2 做离线自检。仅对可比的两份统计用 compare。缺失的指标不补数。
