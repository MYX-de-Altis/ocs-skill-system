---
name: ocs-response
description: OCS 对局中依据己方战略或上级战术意图处理当前待决，适用于拦截、防御补给、领衔、损失分配和撤退等响应。使用已有检查点提交选择并恢复结算。
---

# 处理当前询问

读取同级 [ocs-play](../ocs-play/SKILL.md)。S 指向该技能的 scripts，R 为己方会话。先运行 `python -B S/ocs.py run R`。只响应当前盘面的一个 pending。对方阶段没有本方待决时保持等待，不生成行动、不移动算子、不轮询。仅收到文字询问且没有匹配的本地待决时，只给建议。

## 接回同阶段的一批结果

只使用对局双方授权交接的本地批次。检查它从当前快照开始、同一模组和阶段、由对方执行且回放 MATCH。确认是原待决的 resume，或对方行动新产生的本方待决。跨阶段、多批、缺少检查点或来源不明时停下对账。

1. 用 `python -B S/tools/ocs-decision-harness/memory/cli.py head DB` 查看己方记忆库的 seq 和 snapshot。若批次尚未同步，用 `python -B S/tools/ocs-decision-harness/memory/cli.py sync DB BATCH --expected SEQ --source PREVIOUS_VSAV --module MOD`。DB 是己方已绑定的记忆库，BATCH 是带 request.json、checkpoint.json、turn.vsav 和 turn.vlog 的已核验目录。不要导入对方会话或私有记忆。
2. 用 `python -B S/ocs.py run R` 接回原等待指令。工具核对批次、权限与待决，按新指令的 skill 继续。新待决须核实本方意图、M0 和盘面绑定。不得把收到的答复当作本方新订单再次执行。

## 选择

1. 对照 scope.side、instruction.id、snapshot 和 pending 的 actor、choice、目标与候选。异方决定留给对方。已有 EXECUTE/resume 直接核对已选答案，不重复分析。
2. 使用玩家给出的战略或上级战术意图，或从当前有效的 plans、order.files.context 读取相关目标、必须保留的资产、可承受损失和期限。核对对应规则与可见盘面。只需一种足以判断的意图。意图冲突、规则缺口或任务归属不明时保留待决，请玩家裁定。上下文中仅因本次 pending 标明 WAIT 时可分析答复。
3. 比较合法候选对目标的影响、即时损失和后续机会成本。若允许，纳入不响应选项。需要时调用 [战术工具](../ocs-tactics/SKILL.md) 的 field 或 probability 只读查询。只在己方记录选择和简要依据，不向对方发送计划或记忆。

## 答复与执行

* MODEL/choice 已委托时，用 `python -B S/ocs.py submit R FILE` 提交。proposal 直接填引擎要求的值，保留原类型。存在 choices 时只能选其中一项。无枚举时按原结算步骤要求填写。不得追加 tasks、指定骰点或引入其他行动。有 cache_review 时按 ocs-play 复核。
* 例如上级要求保留唯一战斗机掩护补给线，且已核实此次目标在保护范围外、允许放行，可提交 `{"id":"当前指令ID","proposal":"pass","evidence":["本回合护航指令","当前目标与可用拦截机清单"]}`。实际使用时替换为真实依据。
* WAIT 且决定属于本方玩家时，给出建议并等待真实答复。取得答复后用 `python -B S/ocs.py confirm R FILE` 提交 id、decision、source。战略意图本身不授予操作权限。
* 只对匹配的 EXECUTE/resume 按 [正式批次](../ocs-tactics/SKILL.md#正式批次) 调用 `execute.py preview` 和获批后的 `commit`。核对当前 turn.vsav、相邻 checkpoint.json、己方权限和订单中的 answer。只让工具恢复原结算链，沿用原骰和已付款。禁止自行落子、推进阶段或另起批次。
* 核对 MATCH 和下一指令。新的本方待决单独处理。对方待决或对方仍有行动权时交还控制并等待。只报告公开结果。核验失败保留原目录，按 ocs-play 恢复。
