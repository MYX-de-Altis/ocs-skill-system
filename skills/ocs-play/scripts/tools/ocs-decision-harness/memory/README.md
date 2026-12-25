# OCS 记忆管理器与规则检索器

本机 Qwen 入口及回测见 [embedding](../embedding/README.md)。`recall DB "问题" --at 4` 仅检索该版本和视角的有效记录。规划时 related_memory 仅列建议，预算不足先舍弃。规则 search 优先精确匹配，可通过 `--semantic hybrid` 强制混合排序，`only` 只用向量，`off` 关闭。正式 rules 和 resolve 仍按规则集核对。

从 web_battle 目录运行下面的 PowerShell 命令。当前环境已有 Python、jsonschema 和 pdftotext。本模块只读规则原件、VSAV 和已发布的执行器批次。数据库按一方一分支隔离。CLI 通过 UTF-8 JSON 输出与主程序连接，失败写 stderr 并返回退出码 2。

## 先看两个现成的读点

```powershell
$m = 'ocs-decision-harness/memory'
$cli = "$m/cli.py"
$db = "$m/local/demo.sqlite"
python -B $cli head $db
python -B $cli context $db resume --focus A1
python -B $cli handoff $db Allied
python -B $cli context "$m/local/replay-test.sqlite" resume
python -B $cli search 8.1b --source ocs
python -B $cli search 9.2 --source zh
python -B $cli search 突袭
python -B $cli rules $db --topic overrun --topic defender_supply --depth 1
```

demo.sqlite 由 [原设计样例](../memory-design/example/HEAD.json) 建立，seq=4。攻方已付，等待 Allied 选择防御补给。3T 库存中仍预留 1T 和 2T，空闲 0T。replay-test.sqlite 来自本机第 06 段存档及已有 replay07 验证输出。反应环节第 10 节点的玩家回合归 Axis，环节和待决方均为 Allied。这是测试副本，不能代替对局现场。

只有 handoff 的输出设计为向待决方提供的最小信息。context、get、history、export、原库和演示文件都属于己方私有资料。不要把整个模型输入传给 VLOG。handoff 只允许取 actor、choice、combat 和时点，请在生成检查点时就使用可公开的标识。

## 从头建立

```powershell
# 默认按现有目录寻找六份本地 PDF。初次或原件变更时执行
python -B $cli build
# 选择未用过的数据库名
python -B $cli init "$m/local/example2.sqlite" --demo
$base = 'GB2_CB_T1_06_B34.32/T1_06_B34.32_Reserve.vsav'
$mod = '../../CaseBlue GBII v6.22.0.vmod'
$game = "$m/local/my-campaign.sqlite"
python -B $cli init $game --game GB2 --side Axis --vsav $base --module $mod --first Axis
python -B $cli head $game
```

- 使用 --game 初始化空战役，M4 的 turn_limit=0 表示尚未配置。默认 plan_only，M5 标为 partial。--first 按实际先手提供。直接读取的是该档原有 SoP，旧档指示器可能滞后。使用匹配的执行器验证或校准后再续局。
- 用 --seed 目录导入 v0.1 的 HEAD.json 及其引用文件。合成检查点仅供 simulation_only 使用。每库只允许本方和 public 记录。
- 新的已发布批次用 `python -B $cli sync $game $batch --expected 1` 读取。若建库时没有绑定 VSAV 和 VMOD，首次同步加 `--source $base --module $mod`。后续需连续匹配起点指纹。重复同步完全相同的已发布请求，返回当前读点。未发布的恢复日志应由原执行器沿原目录恢复。
- sync 对照已有 MATCH、原请求、事件、付款差额、原骰、原生 SoP、文件指纹与上批状态，没有重新启动 Java 回放。仅支持当前无隐藏的 GBII+CB 6.22 联图。只提取能识别所属方的算子，场外、未知坐标和未识别标志须单独核验。持有方、调动和预留来自管理记录，不能从地图上的位置猜测。

## 调用约定

1. 用 `head` 读取 seq、scope、盘面和待决信息。用 `list $db --level M3 --match 中央`、`get $db S1`、`history $db` 查看记录。可加 `--at 4` 读取历史版本。导入第 4 版时若只有第 2 版的事件摘要，没有第 2 版盘面，查询第 2 版会拒绝。
2. 用 `context $db tactical --focus T1B --topic overrun --asset U1 --tag terrain` 组装输入。职责取自 [profiles.csv](../memory-design/profiles.csv)，阶段取自 [sop.csv](../memory-design/sop.csv)。可用 grand_strategy、organization、direction、turn_plan、tactical、execute、resume、review。focus 指向相应对象，执行和续接应给 M0。--asset 可重复指定算子 ID 或格号。--budget 采用紧凑 JSON 字符数，超限保留硬信息并标出 oversize，调用方应缩小任务。所有上下文都带规则、版本及缺口。
3. 输出 ANALYZE 表示只供分析，WAIT 表示有待决事项，BLOCKED 表示缺必要资料，REVIEW_ACTION 表示可送动作合法性审查。allowed_executor_actions 固定为空。工具不代替玩家选择，不会自动生成掷骰、扣款或落子。用 `python -B $cli --out $file context $db execute --focus A1` 保存输入，再用 `python -B $cli check $db $file` 核对读点。该命令仅接受未过期且无阻塞的执行审查包，不是行动授权。
4. 使用 [补丁示例](examples/revise.json) 提交 `python -B $cli patch $db $file`。必填 expected_seq、source、reason，每个变更给 id 和 expect_rev。data 只合并一层，列表整体替换。新增记录给 expect_rev=0 和符合 [Schema](../memory-design/record.schema.json) 的 record。可附 note、links、title 或 retire。绑定在场行动时随补丁给 `"bindings":{"A1":"当前 VSAV 的 SHA256"}`，用 null 解除绑定。M0 余量和阶段起始组须由调用者核定。已发布付款、骰及待决权不能用记忆补丁覆盖。
5. 规则、指令、战役、答复的变更需 player_decision 指向已获确认的出处。记录部分答复使用 `"decision":{"actor":"Allied","pending":原待决对象,"answer":"pay","missing":["source"]}` 的结构。原待决对象必须完整相等，答复只追加到本方版本，最终以执行器的下一批 resume 为准。来源文字由上游负责真实性校验。
6. 试算先用 `python -B $cli fork $db "$m/local/other.sqlite" other`。独立库继承选定快照，旧版留在父库。试算库拒绝 sync。用 `export $db $folder` 将选定读点导出为私有 HEAD 快照、历史 JSONL 和 CSV 索引。导出是审阅格式，复制可写分支请用 fork。

SQLite 存储压缩的完整版本与变更日志，写入使用 BEGIN IMMEDIATE 和版本前置检查。一次重组在一份补丁内同时改动方向、L3、L2、任务、长期指令适用范围和预留。每个存续方向必须有唯一有效 L3，前置依赖不得成环。长期指令独立取入，未关联的文本限制不会由于方向更名自动失效。重组后的任务取舍及冲突由指挥方决定。

## 规则检索与资料更新

- search 是独立资料检索。source 可选 ocs、zh、gb、gbzh、cb、charts，分别为英文通规、中译通规、GBII 英文、中译专规、Case Blue 和中译图表。返回 PDF 物理页码，指定 --length 可展开。题词、条款号和原文关键词都可查询。图表只用于原页定位。中文通规第 4 页未提取出文字，分栏和自动断句也可能有误。
- rules 与 context 使用本局 M5。--topic 可重复，可填 overrun、12.10a 或已启用的 cb:1.3 等。--depth 0 至 2 控制英文通规交叉引用的扩展深度，--tag 可补充地形、单位或特例。专规的主题映射为待核线索，GBII 和 CB 不自动互相覆盖。未启用选规不会作为本局依据。
- [演示组合补丁](examples/rules-demo.json) 和 [规则卡 CSV](examples/cards.csv) 展示选规及阶段条件。在另一个全新的 demo 分支运行此补丁。cards_file、support_file、holdings_file 都相对于补丁目录，替换对应整张表。规则卡替换必须同步升版 M5。覆盖目标用 replaces 填具体卡 ID 或 ocs:条号，注明 basis 和 verified=yes。玩家裁定用 source_id=player 加 ruling，剧本用 source_id=scenario 加 scenario，分别匹配 M5 的 rulings、scenario_overrides，不能仅凭相同关键词覆盖通规。
- [辅助表](examples/support.csv) 可存 arrival、terrain、observation、experience、assignment、alert。记录适用的 profiles、关联 ID、阵营、知悉区间和可选盘面指纹。类别为 assignment 时可按 asset_id 带出本方算子。未来增援只作为预测资料。预留表遵循 [reservations.csv](../memory-design/example/state/reservations.csv)，多笔付款事件用竖线分隔。不能对同批散装库存同时按格号和算子 ID 预留。
- 更新 PDF 前保留旧索引，使用 `python -B $cli --index $newIndex build` 在新位置生成。相同 --index 放在子命令前。新索引要随 M5 修订用 refresh_library=true 确认绑定。旧读点必须用旧索引；当原件变动时会提示。原文和索引只在本地使用。

## 测试

```powershell
python -B "$m/test_memory.py" -v
```

用临时库覆盖 [14 类验收场景](../memory-design/acceptance.csv)，另测任务环路、版本、检索、选规、条件卡和辅助资料。若工作区没有本地 replay07 样本，真实批次测试会明确标记跳过。此目录不改变其他模块或正式存档。
