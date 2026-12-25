# choice 结算链上的本方选择

使用 Skill System 时按 [ocs-response](../../ocs-response/SKILL.md) 处理 `ocs.py run` 返回的 pending，提交 id、proposal、evidence。下文示例仅说明底层模型协议。只回答当前已委托的选择。

## 先读

- target.pending：待决原对象。actor 必须是本方。
- context 里的检查点、已付事件和原骰、上次确认的移动组和余量。
- 属于对手或未委托的选择不会发到这里；发现归属不对时用 wait 或上报给 player。

## 怎么定

1. 只在规则允许的取值里选。
2. 已付款和原骰不重做、不改写。
3. 没有新依据时调度器会用预设缺省，不会再问；被问到说明这是新问题或有新依据。

## 答复

```json 合格
{"id":"ID","read_point":"RP","proposal":"pass","basis":["当前拦截选项允许放行","目标不在本回合重点掩护范围内"]}
```

## 反例

借选择追加行动（越权）：

```json 反例 overreach
{"id":"ID","read_point":"RP","proposal":"pay","batch":{"tasks":[{"op":"move","units":["U1"]}]},"basis":["有 2T 可付"]}
```

直接改待决对象（越权）：

```json 反例 overreach
{"id":"ID","read_point":"RP","proposal":"pay","pending":null,"basis":["有 2T 可付"]}
```
