# OCS 4.3 回合执行器

**模型传参数执行**　使用 [field 与 resolve](P0.md) 进行区域盘面查询、规则结算、分方交接和回放。下文 apply 是直接提交原生动作的底层接口。

[计算器与概率评估](../analysis_tools/README.md) 使用同一个入口的 `calc` 和 `probability` 子命令。它们只读 JSON，不能放入 apply 的 actions。参见[工具覆盖与缺口](../tool-audit.md)。

[turn.py](turn.py) 接收 VSAV 和 JSON 决策，在隔离的 VASSAL 实例执行，输出可直接交接的 turn.vsav、从本批起点播放的 turn.vlog、请求副本和 checkpoint.json。每个事件对应一个日志步。程序分别打开末档、回放日志，按 ID 比对所有棋子和堆的父堆、位置、原生状态，并检查每一步的 SoP。比对失败不会发布结果。

使用范围是本机无隐藏信息的 Case Blue & GB II 6.22.0。VASSAL 优先匹配 VMOD 所记引擎。仅引擎无法启动、严重故障退出或确认超时终止才换版。命令被拒、编译错误或回放比对失败时单独排查。使用已安装的 Python、javac、VASSAL 自带 JRE、本地 CRT 计算器和项目内 ocs-vassal-turn 脚本。默认路径按当前项目布局解析。主客户端未保存的操作不在输入中。工具不会连接客户端、修改 VMOD、替任何一方作决定。

## 在 web_battle 下运行

```powershell
$tool = 'ocs-decision-harness/vassal/turn.py'
$base = 'GB2_CB_T1_06_B34.32/T1_06_B34.32_Reserve.vsav'
python -B $tool inspect $base --hex B34.32
python -B $tool menu $base 1705647106802
python -B $tool apply $base ocs-decision-harness/vassal/replay07.json tmp/ocs-demo
python -B $tool inspect tmp/ocs-demo/turn.vsav --hex C19.14
python -B $tool verify $base tmp/ocs-demo
```

样例只匹配第 06 段原档，属于回归测试。它把滞留的阶段指示器校准到补给，归还预备标志、翻面、结算六笔费用，进入对方反应并暂停。C19.14 的 8T 支出 1T 后应为 4T 和 3T 两枚。

## 模型调用约定

先用 inspect 获取 sha256、原生阶段、算子 ID 和状态。可组合 --name、--map、--id、--hex、--limit。base_art 只表示底图，当前面以 state 中已识别的字段为准。menu 查询原生可用菜单，返回名称和快捷键。

请求形如 `{"sha256":"起点指纹","actions":[{"event":"T1.001","action":"note","text":"开始"}]}`。文件用 UTF-8。所有事件必须有唯一 event，建议使用回合、行动、环节组成的编号。所有输入和结果都会公开写入 VLOG，隐藏计划需另存。文本使用单行，避免嵌套引号和反斜杠。

| action | 参数及作用 |
|---|---|
| move | ids 为算子 ID 字符串列表，path 为有序目的地列表，不含起点。逐站移动，通过原生 placeOrMerge 入堆。有限预备、增援、阵亡、战后推进和回池均可用 |
| set_state | id、state、value，可带 from 校验旧值。支持 mode 为 move 或 combat，active、reduced、fueled、limited 为布尔值，多步损失用 losses 整数。只在 inspect 列出对应状态时可用 |
| marker | operation 为 place 时指定 type、target 和可选 alias，例如 DG Allied、Out of Supply、Hedgehog。别名用 @ 开头。move 用 id 和 target，remove 用 id。只允许创建和删除通用标志 |
| spend | side、source、amount_T，建议带 purpose。按点扣款并自动找零，耗尽时撤下散装算子 |
| receive | side、destination、amount_T。到达表给出的新增补给，可放空格或增加既有库存 |
| transfer | side、source、destination、amount_T。扣一处并增加另一处，可用于装卸 |
| refit | side、base、level、ids、source。按选定基地和等级核对同格、数量、失活状态，扣 1T 后激活。航母另行处理 |
| roll | count 配合 dice 数组录入原骰，或显式设置 source 为 local 调用本机随机数。两种来源只选一种，原骰随事件进入 VLOG |
| lookup | roll 引用已完成的掷骰事件 ID。地面战斗用 table=crt、attack、defense、terrain、drm、可选 shift。普通地面射击用 table=barrage、strength、可选 shift。返回表上原结果，分损另行操作 |
| phase | expected、next 为 [原生节点编号](../turn-audit/evidence.json)。确定先手时传 first 为 Axis 或 Allied。正常按 0 至 33 推进，校准旧档跳转须给 sync_reason。33 回 0 另传 turn_marker、date_position，换月另传 month_marker、month_position |
| cleanup | side。已知先手时仅在 17 或 32 对应的清理方可用。调用原生 DG、燃油、进击和对方运输破坏清理命令 |
| menu | id 和 command 执行可用的非交互式右键命令。只支持能通过原生回放比对的命令。编辑标签、复制、删除、隐藏信息等命令受限 |
| note | text 公开说明宣告、结果和跳过原因 |
| checkpoint | pending 为非空对象，记录待决方、事项、已付费用等，暂停该批 |
| resume | pending 须与上个检查点一致，decision 给出已获授权的决定。用上批输出目录中的 turn.vsav 作起点，选新的输出目录 |

- 地点可用 GBII 格号（例如 B13.30）、当前算子 ID、堆 ID 或三元数组 `["Turn/Weather",432,119]`。数组表示地图名和像素。GB West 的 A/B/C 坐标仅适用已校准区域。其他图组、边缘接缝、到达框和日期轨优先用既有 ID 或明确坐标。路径每站会移动，路线合法性与 MP 由调用者核定。
- 库存的 side 用 Axis 或 Allied。输入格号只统计该方同格散装补给。输入具体算子 ID 只修改该枚散装补给或车辆。多点车共用一层载荷，数量不能表示时先拆车或换来源。延补队不作普通载货车辆。1 SP 对应 4 T。
- menu 和 cleanup 放在批末，随后重新 inspect。必要时按新快照单独提交下一条。批量计算和阶段切换可以组合。不能在取得对方选择之前预写其决定。
- 同一输入、请求和输出目录重复执行返回已验证结果，不重复支付或掷骰。输出目录相邻的 .journal 保存失败恢复所需的声明和原骰。失败后保留原路径和请求重试。不要通过换目录重新掷骰。分叉目录彼此独立。若进程崩溃遗留 active，先确认该批确已退出再处理残留锁。
- 程序处理已选定的操作。行动资格、天气和专规查表、路线、补给范围、观察与拦截、奇袭条件、CRT 修正和战果选项仍由规则层或玩家判断。回放一致仅证明执行记录可重现。

## 验收

```powershell
python -B ocs-decision-harness/vassal/test_turn.py -v
$env:OCS_NATIVE='1'
python -B ocs-decision-harness/vassal/test_turn.py -v
```

常规测试检查最后一个堆、格号、超支、错误阶段、待决阻断、骰键、查表及历史库存。原生测试额外执行 47 步综合样例、11 步历史复现、3 步交接清理和 1 步原生菜单放置 DG。菜单测试还检查了标志与单位的 ParentID 关联。综合样例只验证接口，刻意使用固定骰、测试路线和测试日期位置，不代表完整合法对局。
