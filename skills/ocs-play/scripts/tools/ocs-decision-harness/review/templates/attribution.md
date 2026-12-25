# 失败归因模板（11.06）

用于一个目标未达成、或达成但代价明显超出预计之后。先冻结决定当时可见的盘面、情报、预算和备选，再看结果。

## 输入

- 目标与结局：事项或计划的编号、当时的验收条件、实际结局。
- 决定当时的记录：决策账里该问题的各次尝试（`python -B loop/cli.py ledger RUN --key 问题键`）、通过的提案和它的 forecast、当时的事实值。
- 事后的记录：执行回执、事件号和原骰、之后的观察。
- 同类样本数：同一做法在本局或以往有几次结果。

## 四类原因和各自的证据

| type | 含义 | 决定当时的依据 | 事后的对照 | 另需 |
|---|---|---|---|---|
| planning | 当时可见的信息已足以看出方案不成立 | ledger 或 plan | fact、memory 或 journal | known_at_decision 为 true |
| intel | 当时的判断与后来查明的事实不符 | memory 或 fact（当时的判断） | event、journal 或 receipt | |
| execution | 方案成立，执行与已授权批次不一致或未做完 | ledger、batch 或 plan | receipt、journal 或 event | |
| random | 方案和执行都无误，结果落在事前已知的不利分支 | ledger 或 plan | event 或 receipt（原骰） | p：该结果的事前概率 |

引用写成“类别:编号”，例如 `ledger:问题键#尝试号`、`journal:57`、`event:T1.R1=3`、`fact:route`、`receipt:12-EXECUTE`、`memory:INT1`。

## 答复

```json
{"target": "bridge", "level": "L1", "result": "failed", "samples": 1,
 "causes": [{"type": "random", "claim": "...", "p": 0.28, "weight": 0.6,
             "evidence": ["ledger:...#1", "event:T1.R1=3"], "counterfactual": "..."}],
 "undetermined": ["证据不足、无法判定的事项"],
 "next_wake": "什么事件发生后再看"}
```

- 每条归因写 claim、counterfactual、weight（0 到 1，合计不超过 1）。分不清的部分留在 undetermined，不凑满 1。
- 只有一个样本时不能只判规划错误：要么同时给出 random 归因，要么在 ruled_out_random 写明为何排除。一次坏骰不能否定方案。
- 不引用决定之后才出现的信息来证明“当时应该知道”。

合格答复见 [examples/attribution-good.json](examples/attribution-good.json)。反例见 [examples/attribution-bad.json](examples/attribution-bad.json)：只凭一次失败的骰就断定方案错误，没有决定当时的依据，没有评估随机因素。

检查：`python -B review/cli.py check attribution 答复.json --run RUN.sqlite`。给了调度器库时会核对 ledger、journal、event、fact、receipt、plan 引用是否真实存在。
