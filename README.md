# OCS Skill System 2.0

新版独立分发。使用一套本地 Python 工具和五个同级技能，由当前聊天宿主组织多轮推演。完整盘面、说明、方向计划和己方记忆保留在磁盘。新聊天只需给出私有目录和开始或续推指令。

## 安装

把 ZIP 解压到**新目录**，在支持项目技能的宿主中打开该目录。入口是 `.agents/skills/ocs-play/SKILL.md`。也可运行 `python -B install.py "已有的空项目目录"` 安装这五个技能。检测到同名不同内容会拒绝覆盖。若从源码目录直接运行，下方路径去掉 `.agents/`。其他宿主可加载同一组 SKILL.md 并提供终端、文件和审批能力。

基础规划需要 Python 3.6+。战役账需要 jsonschema，外接方向台需要 Node.js。正式落子需可信本地 VMOD、VASSAL 安装、Java 编译与运行环境、规则原件与本地索引、同局记忆或建账补丁，以及对应区域标定。包内不含玩家存档、模组、规则全文或私有账。默认离线，不代调外部模型。

## 第一次只打包

复制并修改同目录 init.json。示例为轴心方、仅规划、委托模型拟定 L4 与 ORG。请按真实情况填写，不能把示例当作执行授权。初设长文用文件路径，双方分开建包。示例在解压目录用 PowerShell 运行。

```powershell
$P = ".agents/skills/ocs-play/scripts/play.py"
$R = "D:/OCS/private/axis-T1"
python -B $P pack $R "D:/OCS/input/start.vsav" "./init.json" --note "D:/OCS/input/intent.txt"
python -B $P brief $R
```

也可告诉宿主“用 $ocs-play 2.0，只初始化。盘面、初设和说明分别在这些路径，打包到 R，返回摘要后停止。”把 R 换成新的绝对路径。只打包不会进入战略循环、移子或掷骰。核对摘要里的时点、阵营、未知项与权限。需要改初设时用新目录，保留原包。

## 第二次开始或恢复

在新聊天中输入“用 $ocs-play 2.0 从 D:/OCS/private/axis-T1 开始推演，遵守已设权限，持续到批准终点、需我审批或等待对方。”已经开始时改为“续推”。工具对应命令如下，每行按当前状态择一执行。

```powershell
python -B $P begin $R
python -B $P next $R
python -B $P next $R --wait 300
python -B $P receive $R "D:/OCS/inbox/verified-batch"
```

begin 只用一次。每次 send、receive 或 commit 成功就返回下一指令。按当前 skill 继续。对方阶段只等与己方相关的询问，己方需要对方决定时冻结该链。等待由宿主发起，单次最多 12 小时，超时保留原 id。另一终端可以向同一个 R 执行 receive。没有后台服务、自动发送或跨聊天唤醒。只自动接回从当前快照出发、同一阶段的一批已验证结果。跨阶段、跳过多批和移轨不一致需单独对账。

## 运行范围

- L4 总战略 → ORG 动态方向 → 各方向 L3 → L2 回合计划 → L1 战术分解 → L0 参数 → 预览、审批与执行。任务反馈按影响范围上报。每次只处理当前指令，重复分析受证据与预算约束。
- 2.0 使用独立的宿主调度适配器，集成盘面读取、目标验收、规划、概率、资源与监督工具。它不要求另一个工程目录。只初始化时按文件处理，查询默认分页 3,200 字符。已有长对话的历史不会自动清除，可换新聊天开始。
- 默认 plan_only 只提交参数方案。正式执行通过隔离脚本加载 VSAV，无需打开客户端。当前原生执行适配 Case Blue & GB II 6.22.0 已标定区域，盘面能读取不代表所有地形、算子和规则均可自动裁定。未覆盖时保留缺口。不能保证无人值守走完整场战役。
- 参见 [初设与正式执行](skills/ocs-play/references/setup.md)、[主持协议](skills/ocs-play/SKILL.md) 和 [版本与核验](skills/ocs-play/references/vsav.md)。用 `python -B -m unittest test_system test_v2` 做离线自检。SHA256SUMS.txt 列出发布文件摘要。
