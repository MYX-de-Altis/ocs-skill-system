# 上下文摘要与压缩

一次决策里的对话变长（多轮查询、修复重发），或 materials.oversize 为真时，用摘要替换已有的对话历史。摘要不替换请求本身；下一轮仍以最新请求为准。

## 先压输入，再写摘要

1. 输入包过大：用 `python -B H/memory/cli.py context ... --budget N` 重新组装，或用 `H/model/summary.py` 的 fit。两者只按顺序舍弃 related_memory、notes、estimates、support；规则、约束、待决、缺口、事实一律不删。仍放不下会标 oversize，这时缩小任务或上报，不要硬答。
2. 对话历史过长：取底稿 `python -B H/model/cli.py summary REQUEST.json`，只填 notes，再用 `--check SUMMARY.json` 核对。

## 必留字段（keep，由程序填好，逐字保留）

| 字段 | 为什么不能丢 |
|---|---|
| id、read_point | 答复要原样抄回，错了按过期处理 |
| level、focus、target、question | 这是哪一层的哪个问题 |
| why（grounds、changed、new_evidence、remaining） | 这次调用凭什么成立，复评必须点到 |
| escalations、rulings | 上报和答复的原文，不得转述 |
| must_not、reply | 本层边界和这次允许的答法 |
| limits | 还剩多少轮查询和请求 |
| tool_results | 已做过的查询及结果，不得重查 |
| failed | 已被否决的候选和原因，不得原样再提 |
| context（read_point、result、missing、pending、source_revisions） | 输入的版本、缺口和待决 |

## notes（模型写，合计不超过 limits 的 summary_chars）

- situation：一两句局面概括，只写已核实的。
- considered：比较过的方案及取舍理由。
- open_questions：还没解决、会影响取舍的问题。

不得写进 notes 的内容：核验结论、对手未作的选择、骰点预设、keep 里任何字段的改写版。

## 输入与合格摘要

示例中含一次被否决的尝试。生成和检查这份摘要时均需带上尝试记录。

```powershell
python -B H/model/cli.py summary H/model/examples/request-L1-followup.json --attempts H/model/examples/attempts.json --check H/model/examples/summary-ok.json
```

输入是当前请求（样例 `H/model/examples/request-L1-followup.json`）。合格摘要见 `H/model/examples/summary-ok.json`，形如：

```json
{"schema":"ocs.model.summary/1","of":"14-MODEL","keep":{"…":"底稿原样"},"notes":{"situation":"南路被新出现的敌军堵住，北路 6MP 可达","considered":["直取桥头：赔率不足","先压制再过桥：DG 概率 58%，保留 4T"],"open_questions":["对手是否付防御补给"]}}
```

## 反例

- 把 tool_results 改成“路线已查，可通行”：必留字段被改写，拒收。
- 删掉 failed 里被否决的候选：必留字段缺失，拒收。之后原样再提会被决策账挡下并白费一次预算。
- 在 keep 之外另加 verified 之类的字段：摘要里多出字段，拒收。
- notes 超过字数上限：拒收，删到上限以内。
