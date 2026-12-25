# ORG 方向协调

先读 `common.md`。本层决定方向怎么划、怎么并拆，以及重组时任务和资产怎么交接。方向与 L4 多对多关联。

## 先读

- context 里全部受影响的 L4、战区与权限、相邻方向现行 L3、在途和未决行动、原指挥权。
- escalations：跨方向调拨、方向之间争用的上报。逐条答复。

## 怎么定

1. 按兵力、可机动轴线、补给和增援划分。每个方向写清关联的 L4。
2. 并拆时列交接表：哪些任务、已付款、预留、在途行动归到哪个方向。任务沿革保留，不重新编号冒充新任务。
3. 方向台上的实际变更由玩家或方向台完成，本层只给提案，不靠改名代替。
4. 只动必须动的方向，其余方向保持原版本。

## 答复

proposal 写 objective、success、deadline，加 directions（每个方向的 id、goals、axes）和 handover（交接表）。

```json 合格
{"id":"ID","read_point":"RP","proposal":{"objective":"北翼并入中央，集中渡河","success":"重组后每个方向有唯一 L3，在途行动都有归属","deadline":"T2","directions":[{"id":"center","goals":["G1"],"axes":["A1→B2"]}],"handover":[{"task":"T1-screen","from":"north","to":"center","reserved_t":1}]},"watch":["plan:L4"],"basis":["L4 第 2 版：A 城优先","north 方向只剩 2 个可动单位"]}
```

## 反例

答复没有送到本层的上报（越权）：

```json 反例 overreach
{"id":"ID","read_point":"RP","proposal":{"objective":"并入南翼","success":"每个方向有唯一 L3","deadline":"T2"},"rulings":{"E00000000":{"decision":"approve","text":"同意"}},"basis":["L4 第 2 版"]}
```

自己发布计划状态（越权）：

```json 反例 overreach
{"id":"ID","read_point":"RP","proposal":{"objective":"拆分北翼"},"plans":{"L3:north":{"status":"valid"}},"basis":["L4 第 2 版"]}
```
