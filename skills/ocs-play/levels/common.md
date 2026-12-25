# 各层通用：读请求、写答复

请求是一份 JSON（`ocs.model.request/1`），答复也是一份 JSON（`ocs.model.reply/1`）。结构定义在 `H/model/request.schema.json` 和 `H/model/reply.schema.json`，样例在 `H/model/examples/`。下面代码块里的 ID、RP 和全部业务内容都是示意，照实替换。

## 读请求

1. `role`：这次承担哪一层、决定什么、不得做什么。再读 `role.template` 指向的本层模板。
2. `why`：grounds 为 first 是新问题。为 fact 看 changed 里每个事实的旧值和新值，为 counterexample 看 new_evidence，为 candidate 表示有没评估过的方案。last_attempt 为真时这是预算内最后一次。
3. `instruction.escalations`：送到本层、必须逐条答复的下级上报原文。`instruction.rulings`：上级对本对象上一次上报的答复原文。
4. `materials.files`：context 是记忆库组装的输入，含规则条文、上级约束、缺口和待决。context_result 为 BLOCKED 或有 context_error 时先处理缺口。oversize 为真时先按 `../compress.md` 压缩。
5. `tools`：这次能请求的查询。空表示只能作答。`turn.tool_results` 是此前查询的结果，不要重查。
6. `reply`：id 和 read_point 原样抄回。modes 是这次允许的答法，fields 是这次允许的业务字段。

## 四种答法，必须且只能选一种

**查询**　还缺一项会改变取舍的事实，且 modes 含 query。每条写明 why。同一查询只能做一次，轮数和次数用完后只能作答。

```json 合格 层=L1 景=默认
{"id":"ID","read_point":"RP","query":[{"tool":"field.route","args":{"from":"A1","to":"B2"},"why":"有路则直取桥头，无路改为先压制"}]}
```

**作决定**　给 proposal 和 basis。basis 写所依据的事实名、事件号、规则条款或查询结果。复评时 basis 必须点到 reply.must_cite 里的某一项。

```json 合格 层=L1 景=复评
{"id":"ID","read_point":"RP","proposal":{"objective":"改走北路","success":"移动结束前后续单位有合法通路","deadline":"T1/7"},"batch":{"tasks":[{"op":"move","units":["U1"],"to":"B2"}]},"basis":["route 由 open 变为 blocked","field.route 结果：北路 6MP 可达"]}
```

**上报**　本层权限内已无解，需要上级改约束。七项写全。threatens 写被威胁的、比本层高的确切计划键（取自 scope.plans），或 player。同一上报只交一次。

```json 合格 层=L1 景=默认
{"id":"ID","read_point":"RP","candidate":{"via":"north"},"escalate":{"event":"T1.011","evidence":["field.route#3"],"threatens":["L2:1"],"gap":"原预算内两条路都走不通","tried":["改走北路","推迟一个环节"],"waiting_cost":"错过本回合过桥窗口","needs":"追加 1T 或放宽期限到 T2"}}
```

**等待**　缺事实或缺别人的决定。写明由什么唤醒：事实名、事件号或时点。

```json 合格 层=L2 景=默认
{"id":"ID","read_point":"RP","wait":{"reason":"天气未定，两套安排差别很大","wake":{"facts":["weather"]}}}
```

## 答复上报（计划层）

escalations 非空时，发布计划必须在 rulings 里逐条答复，decision 取 approve、reject、amend、defer，并写 text。defer 另写 wake。上报送达时 grounds 为 counterexample，new_evidence 是 `esc:上报编号`，basis 要点到它。

```json 合格 层=L2 景=裁决
{"id":"ID","read_point":"RP","proposal":{"objective":"打通桥头","success":"移动结束前有合法通路","deadline":"T1/7","guard_t":3},"rulings":{"E1a2b3c4d":{"decision":"amend","text":"准用 1T，期限不变；另一吨仍保留"}},"watch":["air","supply_t"],"basis":["esc:E1a2b3c4d 申请追加 1T","supply_t=8，保留线 3"]}
```

## 反例

没答送到本层的上报：

```json 反例 incomplete 层=L2 景=裁决
{"id":"ID","read_point":"RP","proposal":{"objective":"打通桥头","success":"有合法通路","deadline":"T1/7"},"basis":["supply_t=8"]}
```

复评却不提这次变了什么（证据不足）：

```json 反例 evidence 层=L1 景=复评
{"id":"ID","read_point":"RP","proposal":{"objective":"仍走南路"},"batch":{"tasks":[{"op":"move","units":["U1"],"to":"B2"}]},"basis":["原方案仍然最好"]}
```

作决定不给依据：

```json 反例 evidence 层=L2 景=默认
{"id":"ID","read_point":"RP","proposal":{"objective":"打通桥头","success":"有合法通路","deadline":"T1/7"}}
```

自带核验结论：

```json 反例 self_check 层=L2 景=默认
{"id":"ID","read_point":"RP","proposal":{"objective":"打通桥头"},"basis":["supply_t=8"],"check":{"ok":true,"scope":"structure"}}
```

查询和决定一起交：

```json 反例 incomplete 层=L1 景=默认
{"id":"ID","read_point":"RP","query":[{"tool":"calc.odds","args":{"odds":"3:1"},"why":"看是否值得打"}],"proposal":{"objective":"先打再说"},"basis":["估计"]}
```

用了没列出的工具：

```json 反例 overreach 层=L1 景=默认
{"id":"ID","read_point":"RP","query":[{"tool":"turn.apply","args":{"op":"move"},"why":"直接落子看结果"}]}
```

查询额度用完还在查询：

```json 反例 overreach 层=L1 景=末问
{"id":"ID","read_point":"RP","query":[{"tool":"field.route","args":{"from":"A1","to":"C3"},"why":"再看一条路"}]}
```

上报缺项：

```json 反例 schema 层=L1 景=默认
{"id":"ID","read_point":"RP","escalate":{"threatens":["L2:1"],"gap":"缺 1T"}}
```

等待不写唤醒条件：

```json 反例 schema 层=L2 景=默认
{"id":"ID","read_point":"RP","wait":{"reason":"再等等"}}
```
