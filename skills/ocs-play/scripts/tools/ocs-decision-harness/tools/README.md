# 工具注册与调用入口

把 harness 现有的命令行入口和计算函数登记成统一的 ToolSpec，并提供三样东西：按层级、阶段、权限、模组取工具清单的**筛选器**，带参数校验、统一错误码、超时、互斥和重试的**调用入口**，以及可直接交给调度器的**核算工具映射**。Python 3.6 以上，标准库加 jsonschema；没有 jsonschema 时用内置校验，结论一致。被调用的工具默认用当前这套 Python 运行，可用环境变量 OCS_PYTHON 指定另一套（记忆库的命令要求 jsonschema）。

```powershell
$t = 'ocs-decision-harness/tools/cli.py'
python -B $t validate --sources                      # 校验全部目录，并列出实现里有而目录里没有的子命令
python -B $t filter --role model --level L1 --sop 7 --permission plan_only --module gbii-cb-6.22.0
python -B $t show turn.resolve
python -B $t table writes --md                       # 各登记表，见下
python -B $t call analysis.evaluate args.json        # 经统一入口调用
python -B $t module "../../CaseBlue GBII v6.22.0.vmod"
python -B ocs-decision-harness/tools/test_tools.py -v
```

| 文件 | 内容 |
|---|---|
| [toolspec.schema.json](toolspec.schema.json) | ToolSpec 协议（JSON Schema draft-07） |
| [catalog/](catalog) | 工具目录，按组件分文件。事实来源是各组件的源码和 README |
| [rules.json](rules.json) | 副作用分级、写入范围、角色与层级、核验方法、错误码、默认策略 |
| [modules.json](modules.json) | 模组与规则版本档案 |
| [response.schema.json](response.schema.json) | 调用回报的结构 |
| [registry.py](registry.py) | 读目录、校验、筛选、导出登记表 |
| [invoke.py](invoke.py) | 调用入口和调度器映射 |
| [examples/calls.json](examples/calls.json) | 调用样例及预期结果，测试逐条执行 |

## ToolSpec

| 字段 | 含义 |
|---|---|
| name、version、title、summary、group、status | 工具名（组.命令）、登记版本、能力说明。输入输出或副作用变了就升 version |
| source | 实现文件、文档、负责模块 |
| side_effect、writes、dice | 副作用级别、写入范围声明、骰的用法 |
| compat | 适用规则集、模组及验收状态、运行依赖 |
| phases | 适用阶段（时序表的 segment，`*` 为任意）和前置条件，每条注明由谁保证 |
| permissions | 可调用的角色和层级、所需对局权限、是否每次要玩家批准 |
| input、output | 参数的 JSON Schema 和样例；输出格式和可选的输出 Schema |
| verification | 结果怎么核验，附可复现命令或证据 |
| limits、uncovered | 能力限制与例外；未覆盖的规则 |
| policy | 超时、重试、幂等、并发 |
| invoke | 怎么调用：命令行、本进程函数，或 manual（只能人工使用） |
| scheduler | 可选。能占调度器的哪个核算槽位，以及怎样从调度器的 payload 取参数 |

### 副作用分级

| 级别 | 含义 | 允许写入 | 骰 | 对局权限 | 自动重试 |
|---|---|---|---|---|---|
| read 只读 | 只读已有事实 | output、cache | 无 | 不要求 | 可以 |
| compute 计算 | 对给定输入做确定计算或穷举概率 | output、cache | 无或穷举 | 不要求 | 可以 |
| simulate 模拟 | 在副本、试算库或冻结案例上推演 | 另加 scratch | 另可用测试骰 | 不要求 | 不可以 |
| plan_write 计划修改 | 改方案、记忆库、决策账、规则索引、本地服务 | 另加 plan、memory、ledger、index、service | 无 | plan_only | 不可以 |
| execute 正式执行 | 产生正式批次或正式骰 | 另加 batch | 可用正式骰 | execute，且每次带玩家批准来源 | 绝不 |

登记项不符合所在级别的规则就不会被收进目录。任何级别都没有指向输入存档、对手存档或 VMOD 的写入范围：工具只读输入，结果写到新目录。writes 每项写 scope、target（`param:参数名` 表示写到该参数指向的位置）和 mode（create_new、append、update、replace）。

### 登记表

`python -B $t table <名称>` 输出 JSON，加 `--md` 输出 Markdown：catalog（工具目录）、compat（版本兼容表）、phases（阶段与前提表）、permissions（工具权限表）、writes（写入范围）、verification（核验方法登记表）、limits（限制与例外清单）、policy（超时重试并发）、side_effects、errors、modules、audit（[tool-audit.md](../tool-audit.md) 里的总表）。

## 登记新工具

1. 在自己的组件目录下写 `toolspec.json`（如 `perception/toolspec.json`），格式与 [catalog/](catalog) 里的文件相同：`{"defaults": {公共字段}, "tools": [登记项…]}`。defaults 与每个登记项逐层合并，数组整体替换；policy 可省，按副作用级别补默认值。`harness 根目录/*/toolspec.json` 会被自动发现，也可以用环境变量 OCS_TOOL_CATALOGS 或 `--catalog` 追加。
2. `invoke.argv` 的写法：字符串是字面量，`{参数名}` 替换成必填参数；`{"param":"x"}` 是可选的位置参数；`{"opt":"--x","param":"x"}` 是选项，布尔值只在为真时给出，数组逐项重复；加 `"json_file":true` 时参数若是对象先写成临时 JSON 文件再传路径。`"stdin":"x"` 把参数 x 按 JSON 写到标准输入。本进程函数用 `{"kind":"python","sys_path":".","module":"包名","function":"函数名","pass":"kwargs 或参数名"}`。
3. 工具失败时返回非零退出码，并在 stderr 最后一行给 `{"error":"原因"}`（现有 CLI 的约定）。
4. 跑 `python -B $t validate`。有问题的登记项会连同原因列在 problems 里，不进目录，也不影响其他工具。
5. 新模组先在 [modules.json](modules.json) 加档案（name、version 取自 VMOD 的 moduledata），再到各工具的 compat.modules 里登记验收状态。不读模组数据的工具登记 `{"module":"*"}`。

## 筛选器

给模型会话层取“当前这次调用可以给模型看的工具”。没给的条件不参与筛选。

```powershell
python -B $t filter --role model --level L1 --sop 7 --permission plan_only --module gbii-cb-6.22.0 --format model
```

| 条件 | 含义 |
|---|---|
| --role | player、model、scheduler、executor、reviewer、tool |
| --level | L4、ORG、L3、L2、L1、L0 |
| --permission | 对局权限 plan_only 或 execute。plan_only 下不会返回正式执行工具 |
| --segment 或 --sop | 当前阶段。--sop 按时序表换成 segment，--sop-table 可换表，默认 OCS 4.3 标准 34 节点 |
| --module、--rules | 模组档案 id 或 VMOD 路径；规则集。未建档的模组只留不依赖模组的工具。--verified-only 只留验收过的 |
| --max-side-effect、--side-effect、--group、--text、--callable-only | 其他条件 |
| --status | 默认只取 available；`--status all` 含试验、回归和外部打包脚本 |
| --format | brief（默认，含副作用、写入范围、前提、限制）、model（name、description、input_schema）、full、names |
| --explain | 附带被筛掉的工具和原因 |

输出：

```json
{"criteria": {"level": "L1", "module": "gbii-cb-6.22.0", "permission": "plan_only", "role": "model", "sop": 7},
 "count": 20,
 "tools": [{"name": "analysis.evaluate", "description": "…", "input_schema": {"type": "object", "…": "…"}}]}
```

Python 里用 `Registry().select(fmt='model', role='model', level='L1', sop=7, permission='plan_only', module='gbii-cb-6.22.0')`，返回同一个对象。

## 调用入口

```python
import sys; sys.path.insert(0, 'ocs-decision-harness/tools')
import invoke
out = invoke.call('analysis.evaluate', {'input': {'event': 'barrage', 'strength': 12}},
                  {'role': 'model', 'level': 'L0', 'permission': 'plan_only', 'segment': 'artillery'})
```

命令行等价写法是 `python -B $t call 工具名 args.json --role model --level L0 --permission plan_only --segment artillery`，成功返回 0，失败返回 2。`--dry-run` 只做校验并给出将要执行的命令。

处理顺序：查目录 → 按 input.schema 校验参数 → 权限、阶段、模组检查 → 加锁 → 运行（超时、重试）→ 按 output.schema 校验输出。前面任何一步不过，工具都不会被启动。

**调用上下文**　role、level、permission、approval、segment 或 sop、module、rules。只读和计算工具可不带上下文；带了就按它检查。计划修改和正式执行必须给 role 和 permission。正式执行另须在 approval 写明玩家批准的来源；绑定模组的正式执行工具必须给 module。前置条件里标为 tool 的由工具自己检查，标为 caller、scheduler、player 的入口不替调用方检查。

### 回报

成功：

```json
{"ok": true, "tool": "analysis.evaluate", "version": "1.0",
 "result": {"ways": {"…": 0}, "denominator": 36},
 "meta": {"attempts": 1, "elapsed_ms": 3, "version": "1.0", "side_effect": "compute"}}
```

失败：

```json
{"ok": false, "tool": "turn.inspect",
 "error": {"code": "E_ARGS", "stage": "validate", "retryable": false,
           "message": "/ 'source' is a required property；/ Additional properties are not allowed ('colour' was unexpected)",
           "detail": {"errors": [{"path": "", "message": "'source' is a required property"}]}},
 "meta": {"attempts": 0, "elapsed_ms": 1, "version": "1.0", "side_effect": "read"}}
```

| 错误码 | 阶段 | 含义 |
|---|---|---|
| E_UNKNOWN_TOOL | lookup | 目录里没有，或登记为只能人工使用 |
| E_ARGS | validate | 参数不符合 input.schema，detail.errors 逐条给字段路径 |
| E_PERMISSION | permission | 角色、层级、对局权限或批准来源不满足，detail.reason 说明是哪一项 |
| E_PHASE | permission | 当前阶段不在适用阶段内 |
| E_MODULE | permission | 模组或规则版本不在兼容表内 |
| E_UNAVAILABLE | launch | 找不到解释器、脚本或依赖 |
| E_BUSY | launch | 同一写入对象正被另一次调用占用 |
| E_TIMEOUT | run | 超时，进程树已终止 |
| E_TOOL | run | 工具自身报错，message 是工具给的原因 |
| E_OUTPUT | output | 输出不是约定格式或不符合 output.schema |
| E_INTERNAL | internal | 入口自身的错误 |

`invoke.invoke()` 成功只返回 result，失败抛 `ToolError`（ValueError 的子类，带 code、message、detail）。更多样例见 [examples/calls.json](examples/calls.json)。

### 超时、重试、并发

- **超时**　policy.timeout_s，默认随副作用级别：只读 120 秒、计算 60 秒、模拟 600 秒、计划修改 180 秒、正式执行 1800 秒。超时后连同子进程一起终止（Windows 用 taskkill /T），回报 E_TIMEOUT。本进程函数无法中途打断，只能事后判超时并丢弃结果。
- **重试**　只有 idempotent 为真、级别允许自动重试（只读、计算）的工具才重试，且只在 retry_on 所列错误码上，默认只有 E_TIMEOUT。正式执行的 retries 必须为 0：批次超时或失败后，先在原批次的 journal 上核对，再由调度器的 RECOVER 决定，入口不会重做。
- **并发**　parallel 可任意并行；serial 按 key 所列参数的取值互斥，锁按对象不按工具名，同一个对局库上的 `loop.report` 和 `loop.step` 也互斥；exclusive 按固定锁名全局互斥。等待 wait_s（默认 15 秒）后回报 E_BUSY。锁文件在系统临时目录的 `ocs-tool-locks`，过了持有上限会被当作遗留锁清掉。

## 接调度器

不改 `loop/scheduler.py`。调度器的 `tools` 接受“本进程函数”或“命令行”，两种都能由这里产出。

```python
import invoke
from scheduler import Scheduler
tools = invoke.scheduler_tools({'receipt': 'loop.receipt',                     # 按登记的 scheduler.args 取参
                                'check:L1': {'tool': 'x.check', 'args': {'payload': '$'}}})
s = Scheduler('run.sqlite', tools=tools)
```

- 槽位名沿用调度器的 `check:层级`、`check:*`、`receipt`。args 说明每个参数取 payload 的哪一段：`$` 是整个 payload，`$.receipt.source` 逐层取。
- 返回的函数收调度器的 payload，交给统一入口调用，返回工具结果；失败抛 ToolError，调度器按核算失败处理。
- 写进对局配置时用 `invoke.scheduler_command('x.check')`，得到 `[python, -B, tools/cli.py, slot, x.check]`，可直接放进 game.json 的 tools。
- 现有工具里只有 `loop.receipt` 登记了槽位。`wire.open_()` 本进程登记的 `check:L3`（方向台）和 `receipt`（turn.py 批次）不受影响；要在它之上追加槽位，对它返回的 `sch.tools` 做 update。

## 目前的边界

- 登记的是现在已存在的入口，范围和未登记项见 [tool-audit.md](../tool-audit.md) 的“目录没有覆盖的”。其他模块新增的工具由各自在组件目录登记。
- 输入 Schema 写到命令行参数这一层。`turn.apply` 的 actions、`turn.resolve` 的任务、`analysis.evaluate` 的事件参数只校验外层结构，细节由工具自己检查并以 E_TOOL 报回。
- 多数工具没有 output.schema，只登记了已在源码里确认的必有字段。
- 入口不鉴别调用方身份，context 由宿主如实填写。它防的是误用，不是伪造。
- 除 `gbii-cb-6.22.0` 外没有第二个模组的验收记录，登记为“任意”的工具依据是它们不读模组数据。
