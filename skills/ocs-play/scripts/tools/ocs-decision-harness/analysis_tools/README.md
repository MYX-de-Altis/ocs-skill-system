# OCS 4.3 计算器和 L0 概率评估器

在 `web_battle` 下使用 [turn.py](../vassal/turn.py)。两个入口都只读，不消耗正式骰，不读写局面、记忆或 VLOG。正式行动仍走 [apply 和 verify](../vassal/README.md)。

```powershell
$t = 'ocs-decision-harness/vassal/turn.py'
python -B $t calc ocs-vassal-turn/assets/bridge.json
'{"event":"hip_shoot","aircraft":[12],"damaged":[6],"shift":0,"joint":true}' | python -B $t probability -
python -B $t probability ocs-decision-harness/analysis_tools/examples.json
```

两者均接收 UTF-8 JSON 文件或标准输入 `-`。对象查询一项，数组按原顺序独立计算多项，绝不把上一项结果当作下一项盘面。文件内可用中文结果名。输入错误时整批失败，stderr 返回 ERROR，退出码 2。从 harness 目录也可在 Python 中 `from analysis_tools import calculate, evaluate`，分别传单个字典。

**选择入口**　`calc` 保留原计算器口径，`table` 取 `crt`（默认）、`barrage`、`air_barrage`，依次使用下方地面战斗、地面射击、轰炸参数，去掉 event，地面战斗用 mode 指定 regular 或 overrun。原项目的 [计算核心](ocs_crt_calculator.py) 随 harness 分发，测试比对 bridge/freeze.json 的 SHA-256。正式 lookup 和两个桥头快照生成器默认共用这份表。没有启动原 GUI。

**何时评估**　`probability` 输入一件已确定参加者、支付方式和条件的事件。程序按整数权数枚举独立公平骰的各个分支，合并相同战果。遇到拦截、领防、改目标、选择损失等未决事项，调用方传非空 `pending`，返回 WAIT，不为决定猜权重。没有 pending 表示调用方已核实前提。程序不从 VSAV 推断国籍、射程、观察资格、敌方意愿或部队属性。多个候选方案使用独立批量查询。

## 可以直接复算的例子

[examples.json](examples.json) 的前五项分别给出下列结果。百分数四舍五入，实际结果保留整数权数。

| 输入摘要 | 主要结果 |
|---|---|
| Hip Shoot 单机 12，受损后 6，防空净修正 0，射击净移列 0 | 防空命中 8.33%，目标 DG 或更重 69.68%，至少损失一步 5.44% |
| 轰炸 16、3，受损后 8、0，目标基地 1 级，近程与 Close 抵消 | 目标 DG 或更重 80.32%，至少损失一步 8.91% |
| 地面射击 12，净移列 0，有观察 | 目标 DG 或更重 72.22%，至少损失一步 15.28% |
| Overrun，10 对 24，AR 4 对 2，Close，一级工事 | 守方出现强制损失 19.37%，攻方 67.84% |
| 普通战斗，同一输入 | 守方出现强制损失 13.89%，攻方 72.76% |

`probability` 是战果分布，精确值为 `ways[战果] / denominator`，各分支长度不等时按共同分母折算。要求 `joint:true` 可获得地面战斗或射击的联合分布，行中 ways 共用顶层分母。所有概率均为 0 到 1。boundary 指出下一处结算或决策。概率不能直接当作任务成功率，例如 DG 不保证过桥。

## 事件参数

### regular 和 overrun

- `att, def, ar_a, ar_d, terrain` 分别是已修正的攻防战力、双方领队 AR 和地形。地形取 `open`、`close`、`very close`、`extra close`。工事填 `hedgehog` 0–4，或分别给 `surprise_def_bonus, combat_def_bonus`，不重复传。默认无修正。
- 任一方可用 `att_units` 或 `def_units` 代替该方总值和 AR。每行给字符串 id、strength、rating，可给 factor（默认 1）和 guide（指定领队）。未指定时按最高 AR 计算，需要选择时事先指定。单位输入可另给 `ar_a_adjustment` 或 `ar_d_adjustment`。调用方确认战力倍数和参与资格。
- 先判奇袭，按方向移列，再查 CRT。无奇袭分支不需要实际掷移列骰。看 `odds` 与 `final_odds` 读取目标地形对应的实际赔率，`crt_column` 和 joint 的 column 是原计算器的内部索引名。顶层分布保留表上原文。Overrun 或 `in_exploitation:true` 时另给忽略 e 的 `effective_results`。普通战斗的 `exploitation_by_ar` 仅表示表上 AR 门槛。
- 两方各自的 `mandatory_losses` 和 `p_mandatory` 只计 L。result_points 包括 o，不能全部按步损理解。评估止于分损、选项、退却和推进之前。

### hip_shoot、bombing、barrage 和 flak

- 空中任务填 `aircraft` 和 `damaged` 两个等长数组，按任务损失表顺序列出 1–4 架飞机当前及再受损一步后的射击值，消灭填 0。`hip_shot` 也可用。Hip Shoot 仅限一架且必须有观察。单独 `flak` 只算防空，结果 0 表示未中，1 起为受损飞机序号。四机最弱或最强并列时预先给 `tie`，例如 `{"W":1,"S":4}`，仅填并列项。
- 防空可直接给完整 `flak_drm`。否则由架数、`enemy_air_level`、`hq`（布尔）、`aa`（额外防空点）、`patrol` 计算。处于巡逻区必须传 `fighter` 布尔值。未指定的环境修正按零处理。先判防空，再决定哪架受损，重算剩余火力，不足 1 记 no_fire。joint 中 aircraft_hit 从 1 起，0 为无损，remaining_strength 为实际火力。column 是未受损时的列。
- 地面射击 `barrage` 仅传总火力 `strength`，舰对岸可给 `ship_to_shore:true`。对部队射击可直接给净 `shift`（正数右移），或用 `target_re`（已按规则处理的密度）、terrain、hedgehog、`strat`（目标含战略模式单位）、`spotter`、空中任务的 `short_range` 和 `long_range`（可选规则 21.4）。省略时默认各项移列为 0、有观察。使用净移列时，缺观察的左移须已计入，仍要传 spotter=false 判方括号。三级以上工事以净移列输入时给 `bracket_half_as_dg:true`。距离与观察标志在各防空分支固定，若随损失改变，应先单算 flak，再逐个条件评估。
- `table_results` 保留追加半损骰之前的分布。普通 1/2 各半分成 DG 与 DG+1。空袭、舰炮、无观察、三级以上工事按表注处理 [1/2]。`p_dg` 包含步损，`p_step_loss` 是至少一步，`expected_loss` 是表定损失期望，未按目标剩余步数截断。防空造成的己方损失单列为 `p_flak_hit` 和 `p_aircraft_loss`。

### 其他固定事件

| event | 输入和边界 |
|---|---|
| air_combat | attack_rating、defense_rating，可给净 modifier。算已配对的一轮，双方同时中止时共用一次损失骰。下一轮要重新配对 |
| trainbusting | 空中任务参数。对设施表，巡逻区另加防空修正 |
| port | strength 或空中任务参数，existing_hits 默认 0。返回新增命中数，累计上限 4 |
| airbase | strength 或空中任务参数，target_level 和 planes（0–64）。空袭按该等级计防空。统计降级与各机独立损失检定后的总损失架数 |
| dice_tree | 自定义有限掷骰树，见示例最后一项。每个节点给 dice=1 或 2 和 results，完整列出每个骰和对应的子节点或终局字符串。最多十层，没有决策节点或脚本执行 |

设施不使用普通射击移列。对设施的 Hip Shoot 由调用方先核实单机、观察与国籍，再按目标选 airbase 或 port。trainbusting 不能用 Hip Shoot。

## 验证

```powershell
python -B ocs-decision-harness/analysis_tools/test_probability.py -v
```

测试用原桥头三组分布、五骰逐一穷举、原空袭函数及独立手算值核验。概率工具在本机 Python 3.6 和 3.12 都通过。回放旧版 bridge/reviews 使用项目指定的 Python 3.12，3.6 下观察步骤的校验值与既存答复不一致。

依据为本地 OCS v4.3 规则第 9、10、14 节及 21.4、OCS v4.3 图表中的 CRT、射击、设施、空战、防空与任务损失表。模组专规和特例需要另行核定。
