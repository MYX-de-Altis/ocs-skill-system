# OCS Skill System 1.0

五项 Agent Skills 共用本地 OCS 工具。由宿主会话承担模型决策、审批交互和连续调用。脚本无模型 SDK、无密钥、无外部模型调用。无需启动独立的模型服务。

## 安装与发现

在新项目根目录解压 ocs-skills.zip，保留隐藏的 `.agents/skills`。已有项目建议先解压到空目录，再从解压目录运行 `python -B install.py "项目根路径"`。安装器仅新增五个专用目录，遇到同名不同内容会退出。开发目录的 skills 是源文件，发布包内的 .agents/skills 是同一套内容。

从目标项目根打开新的 Codex 或 DeepSeek Harness 会话。DSH 需要启用 skill 和 skill-filesystem，Git 项目以最近的 .git 所在目录为根。两者都需要允许读取本地文件和调用 Python。宿主的权限策略始终有效。首次可点名 ocs-play 或选择技能，若目录扫描受限可让宿主直接读 `.agents/skills/ocs-play/SKILL.md`。

参考 [Codex Skills](https://developers.openai.com/codex/skills/) 和 [DeepSeek Harness skill-filesystem](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/skill-filesystem/README.md)。

## 可以直接发给宿主的指令

> 使用 ocs-play 和 ocs-review，对内置 B20.25 案例做一次离线推演。由当前会话完成每一帧评分，允许用 seed 42 模拟观测。遇到未授权的敌方分损或 hold 就停。再做一轮配对策略实验，报告成功率和补给、出动代价。禁止改动正式局面。

> 使用 ocs-play，以 example.json 创建独立规划会话，按 L4、ORG、L3、L2、L1、L0 连续分解桥头目标。缺少额度就上报，在 EXECUTE 展示参数、风险与未决事项后停止。

> 续接我指定的 OCS 目录。先读 run 和 review，只处理当前被唤醒的决策。只在当前阵营、授权终点和预算内推进。切换有权方、需要正式掷骰或资料不符时停下来给我审批。

| 技能 | 何时使用 |
|---|---|
| ocs-play | 创建或恢复对局，读调度指令，按权限和停点控制循环 |
| ocs-strategy | L4、方向、唯一 L3、回合目标、资产分配和上报 |
| ocs-tactics | L1、L0、计算器、概率、盘面查询、订单预览与原生回放 |
| ocs-response | 依据己方战略或战术意图答复当前待决，调用原执行器恢复结算 |
| ocs-review | 逐帧推演、独立模拟、收益比较和复盘 |

例如「使用 ocs-play 续推，优先掩护铁路补给线，至少保留一支战斗机。按已批准范围执行。」正式会话的 `delegated` 列出已委托的选择，例如苏方 `["intercept"]`、德方 `["pair_1"]`。本方待决自动转到 ocs-response，未委托时由玩家答复。同阶段的单批对方结果同步到己方记忆后，原会话运行 `ocs.py run` 即可接回。详见 ocs-response/SKILL.md。不启动后台监听或跨会话传输。

## 本机快速验证

在项目根用 PowerShell 运行。下列命令使用不同的新目录。再次运行需换目录或用 status 续接。

```powershell
$env:PYTHONIOENCODING='utf-8'
$s = '.agents/skills/ocs-play/scripts'
$h = "$s/tools/ocs-decision-harness"
python -B "$s/ocs.py" start runs/plan "$s/example.json"
python -B "$s/ocs.py" run runs/plan
python -B "$s/practice.py" new runs/frames
python -B "$s/practice.py" train runs/experiment --seed 42 --rounds 160 --holdout 100
python -B "$h/vassal/turn.py" probability "$h/analysis_tools/examples.json"
```

独立解压目录还可运行 `python -B test_system.py -v`。测试使用临时目录和 Python 标准库，验证分层、上报与唤醒、等待审批、终点、已过期帧、配对实验、工具完整性和安装冲突。离线核心已在 Python 3.6.6 下运行。建议使用受支持的 Python 3 版本。

## 接入正式工具

以 `$h` 为工具根。文档中旧工程的 ocs-decision-harness 前缀均替换成此目录。包内只提取运行所需资料。旧说明中的演示存档、网页方向台、Node demo 样本、回归数据和全局路径未全部携带。

* 规则记忆需要 jsonschema、pdftotext 和玩家自备的规则文件。将 OCS_RULES_ROOT 设为规则根，将 OCS_RULE_INDEX 设为技能目录以外的本地规则索引绝对路径。可复用已核实且能定位原 PDF 的索引。每次调用进程应保持相同配置。
* 方向台需要 Node.js，必要时设置 OCS_NODE。导出真实 PLAN.json 后用 H/directions/l3.cjs status、request、submit。详细格式见 H/directions/L3.md。
* 有 VSAV 时默认先用脚本，不启动 VASSAL GUI。运行 `python -B "$s/vsav.py" check "$vsav" "$mod" "$engine"`，优先匹配同名模组与 VMOD 记录的引擎版本。缺版时用户可以手动安装，默认用本地最近高版、再用最近低版。相同游戏的版本差异只作提示。仅引擎无法启动、严重故障退出或确认超时终止时换版。执行或核验失败时停止交接，单独排查。连续移动放入同一组 tasks，CONTINUE 时继续累积，交接点用 --finish 生成一次末档和回放。试走用 `vsav.py trial`，正式执行用 `execute.py`。详见 ocs-play/references/vsav.md。当前适配器需要 Windows VASSAL（含 jre/bin/java.exe）、javac、Case Blue & GB II 6.22.0、无隐藏状态的 VSAV 和核准区域参数。包内不含游戏文件或引擎。
* 规则与工具说明分别见 H/memory/README.md、H/analysis_tools/README.md、H/vassal/P0.md 和 H/loop/README.md。不要把低级 cli.py report 当作模型答复入口。统一从 ocs.py submit 进入。随包 manifest.json 锁定 52 个本地工具及资料文件，与并行开发中的主目录保持隔离。

```powershell
# 已有索引可跳过 build，已有记忆库可跳过 init
python -B "$h/memory/cli.py" build --root "$env:OCS_RULES_ROOT"
python -B "$h/memory/cli.py" init "$db" --game GB2 --side Axis --vsav "$vsav" --module "$mod" --first Axis
python -B "$h/memory/cli.py" head "$db"
python -B "$s/ocs.py" start "$run" "$config" --memory "$db" --plan "$plan"
python -B "$s/ocs.py" run "$run"
python -B "$s/execute.py" preview "$run" "$vsav" "$mod" "$engine" --profile "$sector"
```

上例先手与阵营只作格式示意。初始化默认规划权限。先由玩家确认战役、规则组合、任务和绑定，按 memory/README.md 维护 M0～M5。执行阶段的批准命令见 ocs-tactics。用户授权通过宿主核实，令牌和 source 是批次绑定与审计信息，无法鉴别批准人。不要关闭宿主审批。正式记忆与 SQLite 调度账以及 VASSAL 目录各自提交，中断按原批次核对，不换目录重掷。

## 自动化边界

* 支持同一次宿主会话多轮工具调用及持久化续接。40 条指令或帧是技能建议的单次交接上限，宿主可能有更低的轮次限制。没有后台常驻服务。
* 脚本校验决策结构。法定动作枚举、局势判断、依赖失效、胜负与保持条件仍需宿主结合工具判读。L1 已分派和 EXECUTE 已提交均不等于达到战略目标。H/loop 调度的任务号用于执行追踪。
* 默认 VASSAL 资料限定 B20.25 桥头区域。其他地形、特殊规则、跨阵营交接、跨日期移轨、未覆盖的强制操作需人工或专用工具接管。另开阵营目录与会话，不共享私有计划。
* 自我迭代在冻结场景下更新局面和动作对应的统计表。默认以 DG 为目标，扣除 T、批次时间、出动和防空受损代价。新策略在配对留出组平均收益提升超过两倍配对标准误且达成率不降时才可继续作为离线先验。此检验只用于筛选。禁止由单次结果改写规则、授权、正式记忆或模型权重。
