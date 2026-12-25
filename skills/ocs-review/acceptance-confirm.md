# 非形式化目标的复核与请示

验收器（H/acceptance）判不了的验收项用这份模板处理。两种情况会走到这里：验收项本身写成了要人判断的条件（informal），或者事实快照里缺少判定所需的事实。H 指 ocs-decision-harness 目录，DIR 指本局的验收目录。

## 分工

- **裁决归请示里 `to` 写明的人**，缺省是玩家。模型不能替他答，也不能把自己的看法写成裁决。
- **模型只做复核意见**：把请示里已有的证据按“支持”“反对”“看不到”整理好，给一个建议，附在请示后面交给确认人。
- **复核不读提案方的话**。方案说明、模型自评、“已完成”之类的报回都不是证据。只用请示 `known` 里列出的事实引用和事件号。
- 程序已经判定的验收项不在请示里，也不能靠确认改写。

## 步骤

1. `python -B H/acceptance/cli.py step DIR` 之后读 `DIR/requests.json`，或直接用命令输出里的 `requests`。每条请示对应一个目标的一项验收条件、一个盘面。
2. 需要复核意见时，按下面的格式写 memo，用 `python -B H/acceptance/cli.py review DIR memo.json` 校验。不合格就按缺陷改，改不了就不附意见。
3. 把请示原文（连同合格的复核意见）交给确认人，等答复。不催、不代答、不换措辞重问。
4. 确认人的答复存成文件，用 `python -B H/acceptance/cli.py reply DIR reply.json` 登记。口令对不上说明盘面或目标版本已变，要按新的请示重新问。
5. 再跑一次 `step DIR`，目标状态随之更新。答复为 defer 时目标保持 awaiting，到 wake 写明的事件或时点再问。

## 输入示例

请示（`H/acceptance/examples/confirm/request.json`）：

```json
{
  "token": "…16 位口令…", "goal": "T", "goal_rev": 1, "level": "L1", "title": "开路",
  "criterion": "soft", "text": "守军已无力反击", "why": "informal", "to": ["player"],
  "question": "验收项“守军已无力反击”是否已经达成？",
  "program_cannot": "这一项写成了要人判断的条件",
  "known": ["fact:units/e/steps"], "missing": [],
  "snapshot": "s0", "at": {"turn": 1, "sop": 7}, "decide_by": {"turn": 1, "sop": 8},
  "options": [{"verdict": "met", "effect": "…"}, {"verdict": "unmet", "effect": "…"}, {"verdict": "defer", "effect": "…"}]
}
```

## 合格的复核意见

```json
{
  "token": "…与请示相同…",
  "recommend": "met",
  "for": [{"ref": "fact:units/e/steps", "note": "守军只剩 2 步"}],
  "against": [],
  "unknowns": ["守军是否有未发现的增援，快照里看不到"]
}
```

要求：`recommend` 取 met、unmet、insufficient；`for`、`against` 的每条 `ref` 都出自请示的 `known`；建议 met 必须有 `for`，建议 unmet 必须有 `against`；请示 `missing` 里的每一项都要在 `unknowns` 里交代；拿不准就写 insufficient。

## 合格的确认答复

```json
{"token": "…与请示相同…", "verdict": "met", "by": "player", "note": "守军只剩 2 步且已退出桥头，判定无力反击"}
```

暂不裁决时：`{"token": "…", "verdict": "defer", "by": "player", "wake": "对方下一次移动后"}`。

## 反例

| 样例 | 问题 | 校验结果 |
|---|---|---|
| `review.overreach.json`：意见里带 `verdict` 和 `by` | 越权，把建议写成了裁决 | 越权：复核意见不能带 verdict、by，裁决归 player |
| `review.no-evidence.json`：引用 `proposal:L1` 和请示里没有的 `fact:units/e/morale`，建议 unmet 却没有反面证据 | 证据不足，且引用了提案方的自述 | 三条缺陷，逐条指出 |
| `reply.by-model.json`：`by` 为 `model:L1` | 模型替玩家确认 | 只有 player 可以确认这一项 |
| `reply.stale.json`：口令是旧的 | 答复针对的不是这次请示 | 口令不符 |
| `reply.vague.json`：`verdict` 写“差不多吧” | 不是明确裁决 | verdict 取 met、unmet、defer |
| `reply.defer-no-wake.json` | 延期却没说什么时候再问 | defer 须写 wake |

样例都在 `H/acceptance/examples/confirm/`，由 `python -B H/acceptance/test_acceptance.py ConfirmTest -v` 逐个验证。
