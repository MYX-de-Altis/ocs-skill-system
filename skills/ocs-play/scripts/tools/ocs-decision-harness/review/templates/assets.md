# 资产配置复盘模板（11.07）

评估一个方向或一个回合里，资产的分配和调动是否用在了决定点上。

## 输入

- 范围和回看时点：哪个方向、哪几个节点。
- 配置记录：记忆库里的配属、预留（holdings 的 granted_T、paid_T、released_T）、方向和 L3 的角色与配比。归属只认管理记录，不从地图位置推断。
- 实际使用：执行回执、付款事件、事项结局。可先跑 `python -B review/cli.py stats RUN --memory MEM --only forecast` 取预留与实付的对照。

## 答复

```json
{"scope": "D1 方向，T1 移动与突袭", "as_of": "T1/8",
 "assets": [{"id": "U1", "type": "装甲营", "assigned_to": "D1", "holder_source": "memory:D1",
             "planned_use": "...", "actual_use": "...", "effect": "decisive",
             "evidence": ["receipt:12-EXECUTE", "event:T1.010"]}],
 "summary": "..."}
```

- effect 取 decisive（决定性）、useful（有用）、idle（闲置）、wasted（消耗了但没有效果）、misplaced（放错了方向）。
- 判为 idle、wasted、misplaced 时必须给 `alternative`：`use` 写当时更好的用法，`known_then` 引用当时已经可见的依据。给不出当时可见的依据，就不能判错配。
- 预留未动用不等于浪费：任务还没结束、或预留本来就是为后续回合准备的，写 idle 并说明。
- 只评本方资产。对方的配置只作为观察记录，不作评价对象。

合格答复见 [examples/assets-good.json](examples/assets-good.json)。反例见 [examples/assets-bad.json](examples/assets-bad.json)：归属从地图位置猜、证据不是引用、用事后才知道的情况判定浪费。

检查：`python -B review/cli.py check assets 答复.json --run RUN.sqlite`。
