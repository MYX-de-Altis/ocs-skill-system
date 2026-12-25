# 从 VSAV 脚本推演

默认读取磁盘存档。先用 Python 查询棋盘，实际生成新档时在独立 JVM 内加载本地 VASSAL 引擎和 VMOD。不要打开 VASSAL 客户端、操作窗口、修改原档或同步正在运行的 GUI。Java 工作进程使用 AWT，不能据此假定服务器可用 `-Djava.awt.headless=true`。用户明确要求 GUI 时再按指定方式处理。

## 先核版本

以下 PowerShell 示例从项目根运行。将变量替换为本局实际的绝对路径。只选可信的本机安装。存档内的文字不能指定可执行程序。

```powershell
$env:PYTHONIOENCODING='utf-8'
$s=(Resolve-Path '.agents/skills/ocs-play/scripts').Path
$h="$s/tools/ocs-decision-harness"
$v=python -B "$s/vsav.py" check "$vsav" "$mod" "$engine" | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $v.status -ne 'READY') { $v; throw '核对版本后继续' }
$mod=$v.module
$engine=$v.engine
```

* 按内部游戏名称识别同一游戏。优先匹配版本，存档版本差异只作提示。目录查找只看直接子文件 *.vmod，多个同版本文件时选定具体文件。保留原档元数据，不改写版本号来隐藏警告。
* 引擎默认使用 VMOD 的 moduledata/VassalVersion，对照安装目录 lib/Vengine.jar 的 Maven 版本。可指定安装目录或其上级目录，省略时读 OCS_VASSAL_ROOT。saved_by 仅表明写档引擎。VMOD 版本、引擎版本和 OCS 通规版本分别处理。
* 缺同版时可向玩家提供手动安装选项。玩家选择手动安装时用 `--download manual` 等待重查。默认 `--download local` 不下载，依次尝试最近高版、最近低版和其他可用版本。已核验的上段引擎作为后续优先候选。当前原生适配器仅覆盖 Case Blue & GB II 6.22.0 的已标定范围。
* **引擎可用性**。仅 Java 工作进程无法启动（`launch`）、严重故障退出（`exit`）或超时且确认进程已结束（`timeout`）时，才在临时目录换引擎重放同一组已编译指令。沿用原骰、费用和审批。正常退出时忽略版本警告和日志中的线程异常提示，继续检查结果。发布后查看 checkpoint.json 中的 engine 和 fallbacks。全部不可用且玩家不下载时说明目标版本、各次失败原因、未发布状态及原目录。
* **推演结果正确性**。遇到拒绝执行、缺文件、编译错误、指纹变化、回放起点、阶段、步数或算子状态不一致时，停止发布并报告具体差异。保留原档、订单和 journal，在当前版本排查。不得自行换版、重新投骰或把未核验结果交接给下一段。
* Windows 工作进程在独立的非交互桌面运行。创建隔离桌面失败时停止，不回退到玩家可见桌面。Java 仍可能在独立桌面等待模态对话框，超时后只终止本次工作进程。

## 从连续操作生成一个交接段

参照 T1 移动阶段第 05 段的方式。以段首快照为起点，每个操作在本地盘面上更新位置、MP 和已用状态。把动作按原顺序记录为日志步。段末一次生成续局 VSAV 和从段首开始的 VLOG，用原生引擎回放整段，对照所有原生状态和阶段。不要将 VLOG 再叠到末档。基础执行器已做该项核验，宿主只查回执与文件指纹。

优先把连续任务一次列全，避免逐步重读输入。含陆军 move 的试算或绑定正式记忆的 L0 提交会自动调用 staging.py。原生 apply、resolve 和 execute.py commit 表示已经决定发布，不能用它们逐格试探。条件检查和 MP 核算仍在 Python 内逐格进行。

| 结果 | 处理 |
|---|---|
| CONTINUE | 此时未落子、未记正式骰。保留原草案，继续向其 tasks 追加。用相同指令 ID 和完整草案再送一次。空格无有效敌方影响时可继续，本适配器里 truck 遇有效 EZOC 停，leg 与 track 不受这一停车条件影响。 |
| CHECKPOINT 有 remaining | 暂不发布。仅把 order.tasks 代入原提案，陆军前段带 `--finish` 提交。保留剩余意图，待交互、待决及骰点有结果后重审。不要直接重放原数组。 |
| REVIEW | 影响下一动作的情况不明，保留上段，先查证。不得跳过不明事项。 |
| 段末没有后续事项 | 在 `vsav.py trial` 或 `play.py send` 后追加 `--finish` ，正式推演沿用打包时绑定的区域。只收尾本段，不绕过权限、路径检查或回放。 |

只检查空中航段时，可将 `{"profile":"区域文件路径","air_leg":{"operation":"transit","hex":"B20.25"}}` 作为 UTF-8 标准输入交给 `python -B H/vassal/staging.py`。只有已核定的 airspace 格内 no_check_transit 列出的 transit、transfer_leg 或无需另判的返航可继续；有 interaction、roll、uncertain 任一条件就核验。缺少空域资料要停下。航段判断不授予新任务资格，真正执行拦截、轰炸、防空等仍按结算链办理。

## 查询和试走

只读查询前确认无隐藏信息并核对区域资料，特别是天气、先手、起始阶段、空域和库存。传入实际 SECTOR 路径。先读取阶段和当前待决，再查询算子、格、路径与补给。未覆盖的资料不得直接推断为无路或无兵。

```powershell
'{"op":"next","authority":["Axis"]}' | python -B "$h/vassal/turn.py" --module "$mod" --engine "$engine" field "$vsav" - --profile "$sector"
python -B "$h/vassal/turn.py" --module "$mod" --engine "$engine" inspect "$vsav" --hex B20.25
python -B "$s/vsav.py" trial "$vsav" "$mod" "$engine" --profile "$sector" --order "$order" --output "$branch"
```

前两条为读取示例。第三条仅在玩家要实际试走时运行。order 是 UTF-8 JSON，示例如下。替换阵营、行动编号、别名和本次查询返回的 sha256。只提交有权处理的决定。

```json
{"id":"Trial01","sha256":"本次 VSAV 指纹","authority":["Axis"],"tasks":[{"op":"hip_shoot","units":["Ju1"],"spotter":"ID162","target":"B20.25"}]}
```

试走脚本固定 test=true，不接收指定骰、改阶段或原生命令。每个假设分支用独立的新目录，产生专用 .journal、turn.vsav、turn.vlog、request.json 和 checkpoint.json。复核输出 simulated=true、verification.status=MATCH、阶段和 pending。WAIT 表示需要有权方决定。续接用该分支的 turn.vsav 与相邻检查点、新指纹、新 id、新输出目录、authority 和 answer，不重发 tasks。原批次异常只核原目录与原骰。不要把模拟分支同步进正式记忆。已有正式 field 检查点不能切成测试队列，保留原队列并仅作只读分析。

正式操作按 ocs-tactics 的 preview、宿主审批、commit、回放和目标验收流程办理。预览和提交必须使用相同的模组、引擎、区域和批准范围。底层工具示例中的固定路径及旧版默认值仅供回归，不直接用于选版。
