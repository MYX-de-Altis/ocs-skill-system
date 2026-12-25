# 初设与正式执行

P 表示 `python -B S/play.py`，S 为本技能的 scripts 目录。R 取新建的己方私有绝对路径，路径有空格时加引号。不同阵营、分支和试走必须隔离。换聊天可以复用 R，运行后不要搬动目录。

## 2.1 可选目标验收

在初设 JSON 增加 goals 数组。以下示例要求在 T1 第 7 节点结束时确认指定单位的位置。替换示例 ID、时点、上级和目标格。目标校验使用 jsonschema 的 Draft 7 支持。

```json
{"goals":[{"id":"G","level":"L1","rev":1,"title":"桥头警戒","parent":"P","issued_by":"L2:1","window":{"deadline":{"turn":1,"sop":7}},"criteria":[{"id":"at","text":"守备部队已到位","condition":{"unit":"1","at":"B1.1"}}],"bind":{"item":"guard","invalidate":["L2:1"]}}]}
```

L2 的 children 中使用 id 为 guard 的 L1 任务。每个事项最多绑定一个目标。也可以从本方有效记忆的 data.acceptance.spec 导入。证据保存在 R/run/loop.sqlite，与调度状态一起提交。2.0 记忆包可续接。增加初设目标时，从已核实的存档新建独立包。

`P tool R acceptance` 查询最新状态。传 `{"id":"G"}` 读取目标或 `{"evidence":"实际证据ID"}` 读取详情。自动验收只从己方可见的 VSAV 索引与时钟取证。不可见单位、未标定控制权、缺失事件和需要人工确认的判据必须核实。缺少证据不得自行判定成功。

## 一次收齐，先打包

最小输入为 VSAV、UTF-8 初始化 JSON 和 R。长文只给文件位置。可一次提供多份 `--note`，以及 `--profile 区域.json`、`--plan 方向台导出.json`、`--index rules.json.gz`。初设可以只做规划。

```json
{
  "game":"campaign_A",
  "side":"Axis",
  "permission":"plan_only",
  "clock":{"turn":1,"first":"Axis"},
  "authors":{"L4":"model","ORG":"model"},
  "directions":["center"],
  "intent":"保护主补给线，保留机动预备队。",
  "facts":{"transport_floor_t":4},
  "budget":{"default":3},
  "delegated":[]
}
```

- game 为本局 ID。side 取 Axis 或 Allied。clock.turn 需按实际填写。clock.sop 省略时读取 VSAV 的阶段轨。第一玩家移动为 7，海空炮击为 8。旧存档可能仍在 0，需核实。阶段冲突只可作无账规划，不得拿覆盖值执行。先手未定可用 null。
- 省略 authors 时 L4 和 ORG 归玩家。仅有明确委托时改为 model。无方向台且没有方向时，ORG 首次发布必须给非空 directions。外接方向台时以其方向为准。可设 stop 为 `{"turn":1,"sop":8}` 等已批准的停止点。
- facts 放已核实的短事实，`P tool R facts` 只列键，用 `{"key":"transport_floor_t"}` 取值。intent 放总意图。长说明通过 `P tool R note` 列目录，用 `{"id":"note1"}` 取小段。文字资料不会自动成为规则、行动许可或判定依据。
- `P pack R VSAV INIT.json --note 指令.txt` 在本地建立盘面副本、分方索引、摘要、初设和文件指纹。需要战役记忆时见下方。只在玩家要求开始时 `P begin R`，启动前核对摘要和初设指纹。运行后的当前状态以调度账与核验批次为准。用 `P next R` 续接，切勿覆盖 R。

## 执行包

真实推演需要玩家明确授予执行权。把配置 permission 设为 execute。delegated 只列允许代答的待决名，例如 `["intercept"]`。它不自动批准落子。仅规划模式也可绑定记忆和规则。

```powershell
$S = (Resolve-Path ".agents/skills/ocs-play/scripts").Path
$P = "$S/play.py"
$R = "D:/OCS/private/allied-01"
python -B $P pack $R "D:/OCS/verified/turn.vsav" "D:/OCS/input/allied.json" --memory "D:/OCS/input/allied.sqlite" --module "D:/OCS/mod/game.vmod" --engine "D:/VASSAL" --index "D:/OCS/ref/rules.json.gz" --profile "D:/OCS/input/sector.json" --note "D:/OCS/input/mission.txt"
```

- --memory 指本方匹配当前 VSAV、模组指纹、游戏、规则库、时点与待决的记忆库。只在 R 里克隆当前版本，原库保持原样。中途接局用已核验批次的 turn.vsav，保留同目录的 checkpoint.json、request.json、turn.vlog。没有检查点时不能从一段说明推定原骰或重建待决。正式对局必须保留外部批次、规则原件、引擎与 VMOD 的原路径。
- 无已有库时改用 --setup PATCH.json。新账内含 RULESET 和 CAM，起始版本均为 1。补丁需 expected_seq=1、source、reason、changes，每项含 id、expect_rev 和 data，新增用 expect_rev=0 和 record。变更规则或战役另需真实 player_decision。格式见 H/memory/store.py 的 fresh 和 edit 及 H/memory-design/record.schema.json。不得为通过校验虚构规则、权限或行动记录。
- 执行前须有 CAM 的本方 side_permissions=execute、核全的通规专规选规、适用的区域和当前行动 M0 绑定。缺失时仅可分析，报告具体缺口。规则可用 `python -B H/memory/cli.py --index INDEX build --root RULES_DIR` 建索引，需要 pdftotext。根目录放 OCS-v4.3-rules.pdf，GB2 子目录的专规文件名见 H/memory/rules.py 的 builtin_sources。用 `P tool R rules` 查询 `{"source":"ocs","query":"14.5"}`，来源还可为已有的 gb、cb 等。不要把全文送入上下文。
- `P tool R board` 传 `{"hex":"B48.13","limit":4}`。field 的单位别名和 board 的原生 ID 分开使用。用 `P tool R packet` 查 `{"key":"order"}` 核对上下文、方向台路径及缺失项。复盘只在阶段或回合结束时按需取 review 和 stats。
- 预览无正式投骰。按版本与核验指引 [vsav.md](vsav.md) 处理执行。执行与对手回档都需要保持批次和记忆链一致。遇到进程中断，核对 R/active.lock 的进程、原订单、审批、journal 以及发布目录后再恢复。不可自动清锁或重投。
