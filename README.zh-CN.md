# OCS Skill System 2.1

[English](README.md) | **简体中文**

[**下载 ocs-skills-2.1.zip**](https://github.com/MYX-de-Altis/ocs-skill-system/releases/download/v2.1.0/ocs-skills-2.1.zip) · [发布说明](https://github.com/MYX-de-Altis/ocs-skill-system/releases/tag/v2.1.0) · [MIT 许可证](LICENSE)

OCS Skill System 帮助你在本地智能体环境（harness）中推演和复盘 OCS 系列兵棋。从 VASSAL 存档导入局面，选定阵营和权限后，就可以从战役目标逐层推演到具体命令。你和当前会话一起做决策，本地脚本负责读盘、核对资源、估算结果，并保存换聊天后续推所需的状态。

在发布页的 **Assets** 下选择 `ocs-skills-2.1.zip`。GitHub 自动生成的源码压缩包使用开发目录结构。发布包已经内置 OCS 工具，可以直接交给你常用的智能体，无需另外克隆 harness 仓库。

## 2.1 目标验收

可在初始化 JSON 里增加 goals，也可以从本方有效记忆的 data.acceptance.spec 导入。分派子任务时使用 bind.item 指定的 ID。工具先查当前可见盘面，达成后跳过模型，阶段结束时记录证据并唤醒需要重评的计划。用 `play.py tool R acceptance` 查询结果。缺少事实时保留待核状态。目标校验需要 Python 的 jsonschema 包，参见[初设示例](skills/ocs-play/references/setup.md)。

构建脚本会对解压后的运行代码执行完整 47 项验收及系统回归。测试样例仅保存在源码仓库。

## 选择运行环境

| 宿主 | 项目配置 | 启动方式 |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/skills/) | 打开解压后的项目，保留 `.agents/skills/` 目录。 | 在对话中指定 `$ocs-play`。 |
| [DeepSeek Harness（DSH）](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/skill/skill-filesystem/README.md) | 将 `.agents/skills/` 放在项目根目录，并启用技能注册与本地文件插件 `@deepseek-ai/dsh-skill` 和 `@deepseek-ai/dsh-skill-filesystem`。 | 请 DSH 使用 `ocs-play`。 |
| [Claude Code](https://code.claude.com/docs/en/skills) | 将 `.agents/skills/` 下五个 `ocs-*` 文件夹一起复制到项目的 `.claude/skills/` 下，保留同级目录结构。 | 输入 `/ocs-play`。 |

使用 Claude Code 时，确认 `.claude/skills/ocs-play/SKILL.md` 存在。运行下文命令时，将路径里的 `.agents/skills/` 换成 `.claude/skills/`。包内安装脚本只会安装到 `.agents/skills/`。

## 直接把 ZIP 交给 harness

选择能解压文件、读取项目技能和运行本地 Python 命令的 harness。上传 ZIP 或给出本地路径，然后粘贴下面这段话。

> 将 ocs-skills-2.1.zip 解压到一个新的空项目目录，保留隐藏的 .agents 目录。读取 .agents/skills/ocs-play/SKILL.md，确认五项 OCS 技能齐全。在 .agents/skills/ocs-play/scripts 下运行 `python -B play.py --help` 和 `python -B tools/ocs-decision-harness/tools/cli.py validate`。报告缺少的依赖后停止，不打开存档，不开始推演。

也可以在解压后的项目根目录自行检查。

```sh
python -B .agents/skills/ocs-play/scripts/play.py --help
python -B .agents/skills/ocs-play/scripts/tools/ocs-decision-harness/tools/cli.py validate
```

第一条命令应列出可用操作，第二条应返回 JSON 报告，其中 `problems` 为空数组。两项检查都不需要游戏存档。如果 harness 只在启动时发现技能，请将解压目录作为项目打开，再新建会话。包内大部分技能说明和示例使用中文。

如需装入已有项目，先在其他位置解压，再从解压目录运行 `python -B install.py "已有项目路径"`。安装器将五项技能复制到项目的 `.agents/skills/`，遇到内容不同的同名技能会停止。保留解压目录中的 `init.json` 作为初设模板。从 1.0 升级时，建议另建项目目录，保留原有会话。

## 第一次推演

1. 复制 `init.json` 为 `my-game.json`，填写对局编号、阵营（`Axis` 或 `Allied`）、回合、先手、作战方向和意图。示例把 L4 总战略和 ORG 方向规划委托给 harness。希望自己决定这两项时，删除 `authors` 字段。
2. 保持 `permission` 为 `plan_only`。在共享项目以外为当前阵营和分支选一个尚不存在的私有目录。各方各建一份。
3. 把存档、初设文件和私有目录的路径交给 harness。将下文的示例路径换成实际路径。

> 使用 ocs-play 2.1，只初始化。存档为 D:/OCS/input/start.vsav，初设为 D:/OCS/input/my-game.json，打包到 D:/OCS/private/axis-T1。报告阵营、回合、阶段、权限、警告和未知项，然后停止。

核对摘要与存档。准备就绪后，可在原聊天或新聊天中发送下面的指令。

> 使用 ocs-play 2.1，从 D:/OCS/private/axis-T1 开始或续推。遵守已设权限，持续到批准终点、需要玩家决定或等待对手交接时停止。用中文列出拟议命令和未解决的风险。

### 用命令行操作

在解压目录打开 PowerShell，先打包并查看摘要。长说明可在 `pack` 命令末尾加上 `--note "D:/OCS/input/intent.txt"`。

```powershell
$play = ".agents/skills/ocs-play/scripts/play.py"
$run = "D:/OCS/private/axis-T1"
python -B $play pack $run "D:/OCS/input/start.vsav" "D:/OCS/input/my-game.json"
python -B $play brief $run
```

根据 `brief` 返回的状态选择一条命令。开始后请保留私有目录的原路径。

| 状态 | 命令 | 使用时机 |
| --- | --- | --- |
| `PACKED` | `python -B $play begin $run` | 核对初设后开始，只执行一次。 |
| `STARTED` | `python -B $play next $run` | 获取当前指令，换聊天后也用它续推。 |
| `PAUSED` | `python -B $play resume $run` | 玩家明确解除暂停后恢复。 |

### 等待对方与交接

收到 `WAIT_HANDOFF` 时，可运行 `python -B $play next $run --wait 300` 等待五分钟。超时后保留原待决指令。收到对方已核验的批次后，运行 `python -B $play receive $run "D:/OCS/inbox/verified-batch"`。自动接回仅适用于从当前快照出发、同一阶段的一个批次。跨阶段、跳过多批或移轨不一致时需单独对账。

## ZIP 包含什么

包内有五项技能及其本地工具、操作说明、模板、配置、`init.json` 和 `install.py`。无需另行下载 harness 仓库。脚本不会代调外部模型。

| 技能 | 职责 |
| --- | --- |
| [ocs-play](skills/ocs-play/SKILL.md) | 导入局面、维护回合状态、在需要审批时停下。 |
| [ocs-strategy](skills/ocs-strategy/SKILL.md) | 从 L4 总战略、ORG 方向划分推演到各方向的 L3 和 L2 回合计划，分配资源。 |
| [ocs-tactics](skills/ocs-tactics/SKILL.md) | 完成 L1 战术分解，比较方案、估算代价并准备 L0 命令参数。 |
| [ocs-response](skills/ocs-response/SKILL.md) | 在本方委托权限内处理待决选择，接回原流程。 |
| [ocs-review](skills/ocs-review/SKILL.md) | 核对结果、比较备选方案、复盘先前决策。 |

## 环境要求与适用范围

- **基础规划**需要 Python 3.6 或更高版本。建议使用仍受支持的 Python 版本，并允许 harness 读取本地文件和使用终端。
- **战役记忆、数据结构校验和完整测试**需要 `jsonschema`。在同一个 Python 环境中运行 `python -m pip install jsonschema` 安装。可选的方向工具需要较新的 Node.js。
- **正式执行**需要玩家明确授权、兼容的 Windows VASSAL 安装、Java 工具链、可信的 VMOD、本地规则原件和索引、战役记忆或建账数据，以及匹配的区域标定。原生执行目前覆盖 Case Blue & GB II 6.22.0 的已标定区域。能读取存档的局面中仍可能有未覆盖的地形、算子或规则。
- **私有资料**由各玩家自行保管。请自备存档、模组和规则书，分开保存双方的笔记和记忆。系统没有后台监听服务，也不会自动向对手发送文件。

正式执行和交接流程详见[初设指南](skills/ocs-play/references/setup.md)和 [VASSAL 核验指南](skills/ocs-play/references/vsav.md)。

## 从源码构建和验证

开发目录使用 `skills/`，发布包将技能放在 `.agents/skills/`，供 harness 自动发现。在源码仓库根目录运行以下命令。

```sh
python -B -m unittest test_system test_v2
python -B skills/ocs-play/scripts/tools/ocs-decision-harness/acceptance/test_acceptance.py -v
python -B build.py
```

构建脚本会先在新目录解压并测试，成功后才替换 `ocs-skills-2.1.zip` 并输出 SHA-256 摘要。发布页列出了已上传安装包的校验值。

## 许可证

项目代码和配套文档采用 [MIT 许可证](LICENSE)。分发软件副本或其实质部分时，请保留版权和许可声明。第三方游戏、模组、规则书和商标的权利归各自权利人所有。
