# 复盘与能力评估

对局之后用的工具：统计决策质量和 harness 运行质量，对比版本，管理跨局经验。Python 3.6 以上，经验库需要 jsonschema。

- 对调度器库（决策账、journal）和记忆库只用只读连接，不写入。
- 结果只作复盘用途，不回写调度器，不作为当前决定的输入。经验检索是唯一会回到决策前的出口，它只给建议，并且不带本局当前时点之后的样本。
- 不绑定模组：统计只依赖调度器库的结构；游戏、剧本、模组名都是数据。

从 `ocs-decision-harness` 目录运行。输出为 UTF-8 JSON，失败写 stderr 并返回 2。

```powershell
$cli = 'review/cli.py'
python -B $cli stats RUN.sqlite                       # 全部统计
python -B $cli stats RUN.sqlite --only intercepts     # goals calls intercepts autonomy tools rules forecast
python -B $cli stats RUN.sqlite --memory MEM.sqlite --usage usage.jsonl --prices prices.json --outcomes outcomes.json --label v2
python -B $cli compare a.json b.json                  # 版本对比
python -B $cli check attribution reply.json --run RUN.sqlite
python -B $cli lesson LESSONS.sqlite add draft.json --by review --reason "T1 复盘"
python -B $cli lesson LESSONS.sqlite search context.json
python -B review/test_review.py
```

## 运行质量统计（stats）

| 段 | 内容 | 数据来源 |
|---|---|---|
| calls | 各层模型指令数、决策账尝试数和结局、预算与追加 | journal 的 MODEL 指令；question、attempt、grant_log |
| intercepts | 调用前被拦下的次数（no_new_basis、no_stated_effect、budget）、原样重提（repeat）、执行器拒绝后撤回（revoked）、决策账直接挡下、复用旧结论或缺省作答、语义缓存复核 | attempt 的 outcome 和 note；EXECUTE 指令的 answer.source |
| autonomy | 执行器自动完成与玩家动手或确认的比例、发给玩家的各类等待、接管次数、停止原因 | journal 的 EXECUTE、ADVANCE、RECOVER、WAIT、STOP |
| tools | 各类工具指令的发出数与失败率、回执状态、冻结与恢复率、核算工具的通过与否决数、耗时 | journal；attempt.note 的 checked_by |
| rules | 核算与执行器给出的缺陷（按 kind 和条款号归类）、过窗未办和节点末未完成的事项 | attempt.reasons；CLOSE 和 ADVANCE 指令 |
| goals | 各层事项的结局和完成率、各层计划的状态与重规划次数、有验收结论时的目标达成率 | 调度器最终状态；outcome 事实；记忆库 M1 任务状态 |
| forecast | 见下节 | |

接管只算本应由 harness 完成、最后交回玩家的情形：无依据可重算（unresolved）、玩家否决核对、已委托的本方选择退回玩家、计划外停止。玩家按分工确定 L4 和方向不算接管。

调度器库里没有的数据不估算，在各段的 `missing` 里写明：

- **token、费用**：调度器不调用模型，也不记用量。由模型会话层按指令 id 写运行计量文件，每条 `{"id":"12-MODEL","model":"...","input_tokens":1000,"output_tokens":500,"cost":0.01,"seconds":4}`。没有 cost 时按 `--prices`（`{"模型":{"input":3,"output":15}}`，每百万 token）折算；没有单价的不计价。
- **耗时**：journal 目前没有时间列。计量文件里给了 seconds 就用它；journal 以后加了 `at` 列会自动使用。
- **缺陷归类**：核算工具返回 `{"id","kind","rule","text"}` 时按 kind（rule_error、omission、resource、format 等）和条款号归类；只给自由文本的列为 unclassified。
- **核算工具自身报错**：调度器整笔回滚，库里不留痕迹，统计不到。

## 预计与实际（forecast）

字段见 [forecast.schema.json](forecast.schema.json)。

- 预计：模型提案里的 `proposal.forecast`，随提案通过核算进入决策账。可给 p_success、loss.own、loss.enemy、supply_T、finish。
- 实际：事实 `outcome:<目标>`，由执行回执的 facts、节点末核对或独立验收报入；也可用 `--outcomes` 给文件，只补事实里没有的目标。可给 success、loss、supply_T、finished、rolls。
- 预计必须先于实际入账，否则按事后补写剔除（`forecast_after_outcome`）。结果来自文件时无法证明先后，标 `order_unverified`。
- 输出：成功率的校准（分箱、Brier）、损失和补给的平均误差、完成时点相差的时序节点数。样本少于 10 个标 `small_sample`。

现有记录的核对结果：

| 项目 | 现在有什么 | 缺什么 |
|---|---|---|
| 成功率 | 没有。调度器、决策账、记忆库都不记预计成功率 | forecast.p_success；outcome.success 须来自独立验收 |
| 损失 | 没有预计，也没有结构化的实际损失 | forecast.loss、outcome.loss |
| 补给 | 记忆库有 M2 的 budget_T 和预留的 granted_T、paid_T、released_T。`--memory` 时在 `supply.reservations` 给出额度与实付对照。这是额度，不是预计消耗 | forecast.supply_T、outcome.supply_T |
| 时间 | 调度器事项的办理窗口和结局（窗口内完成或过期），在 `time.windows`；记忆库 M2 有 deadline | forecast.finish；事项办结时点已能从 journal 得到 |
| 完成率 | 调度器事项结局、计划状态、记忆库 M1 任务状态 | 上层目标是否达成的验收结论 |

## 版本对比

保存两局 stats 输出，用 compare 比较。独立包使用根目录 test_system 和 test_v2 测试。

## 复盘答复的检查（check）

模板在 [templates/](templates)：[失败归因](templates/attribution.md)、[资产配置](templates/assets.md)、[经验提取](templates/lesson.md)，各附合格答复和反例。`check` 只查证据要求是否满足，不判断结论对错。给 `--run` 时核对 ledger、journal、event、fact、receipt、plan 引用是否存在。

## 经验库（lesson）

独立的 SQLite 文件，跨局使用，与调度器库和记忆库分开。结构见 [lesson.schema.json](lesson.schema.json)。

- **结构**：kind（tactical、strategic、harness）、statement、scope、applies、boundaries、counterexamples、proposed_change、evidence、status。
- **适用范围**：scope.level 取 general（全部 OCS 游戏）、game、scenario；可另限 module、rules_version、side。
- **样本**：evidence 每条给 match（对局或实验）、ref、kind（support 或 counter），本局样本另给 branch 和 point。样本只能追加。支持数、反例数和涉及的对局数由样本算出，不单独存。
- **状态**：candidate → verified（至少 2 个支持样本且多于反例，写 verified_by）；disputed（登记了冲突）；superseded、retired、overruled 为终态，不能再改。
- **历史**：每次修改追加一个版本，写修改人和理由，旧版本可按版本号读出。

| 操作 | 文件内容 |
|---|---|
| add | 经验记录，status 必须是 candidate |
| revise | `{"id","expect_rev","patch"}`，patch 按顶层字段覆盖，值为 null 表示去掉 |
| evidence | `{"id","expect_rev","sample"}` |
| conflict | `{"a","b"}`，双方转为 disputed |
| overrule | `{"id","source"}`，source 为推翻它的条款号、裁定或事实出处 |
| search | 情境，见下 |
| get、history、list | 不需要文件，get 和 history 用 `--id` |

写操作须给 `--by` 和 `--reason`。

检索情境：`{"game","scenario","module","rules_version","side","level","segment","tags","text","facts","overridden_rules","match","branch","clock","today"}`，都可省。默认只给 verified，`--candidates` 才带候选。

### 经验的优先级

固定为：正式规则 > 玩家裁定与剧本规定 > 本局事实 > 长期指令 > 经验。由下面几条保证，都有测试：

- 记录结构不允许规则正文、规则覆盖、事实、批次这类字段；经验库只有一张表，代码不写调度器库和记忆库。
- 检索结果固定带 `authority: advisory` 和优先级顺序，每条带 `advisory: true`，不含可直接执行的内容。
- 经验的 assumes 与情境里的本局事实不符时不给（fact_mismatch）；前提未能核实的照给，但列在 unchecked_assumptions。
- 经验依赖的条款出现在情境的 overridden_rules（本局被裁定、剧本覆盖或未启用）时不给。被规则推翻的经验用 overrule 标为终态。
- 本局自己的样本只算同一分支、时点早于当前时点的；剩下的支持样本不足时不给（insufficient_prior_evidence）。这样回到较早时点或在试算分支上，不会把之后的结果带回来。

## 目前的边界

- 预计值和实际值的字段已定，但现在没有模块在写：规划模板不出 forecast，执行回执不报损失和补给。真实对局的偏差统计要等这两头接上。
- 回归用例固定的是调度器这一层的局面和骰结果。固定真实存档加固定骰、经执行器跑完的用例还没有。
- 经验检索按标签、范围和文字重合排序，没有接向量检索。检索结果还没有接进记忆库的 context 组装。
- overridden_rules 由调用方给出，本工具不读本局规则集。
