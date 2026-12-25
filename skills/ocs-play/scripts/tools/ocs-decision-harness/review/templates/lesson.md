# 经验提取模板（11.16）

从一次复盘里提取可复用的战术或战略经验，写成候选经验入库。经验只是建议，永远排在规则、裁定、本局事实和长期指令之后。

## 输入

- 已通过检查的失败归因或资产复盘答复。
- 对应的样本引用：决策账问题键、事件号、journal 序号、离线实验文件。
- 本局的游戏、剧本、模组和规则集版本。

## 答复

结构见 [../lesson.schema.json](../lesson.schema.json)。

- statement 写成“在什么情况下倾向怎么做”，一两句话。不写规则条文，不写“必须”“不需要支付”这类改变规则的话。
- scope.level：对全部 OCS 游戏都成立写 general；只在某个游戏成立写 game 并给 game；只在某个剧本成立写 scenario 并给 game 和 scenario。拿不准就取更窄的一档。
- applies：levels、tags 用于检索；assumes 写适用前提（事实名和取值）；rules 写它依赖的条款号。
- boundaries 至少一条。counterexamples 写已知反例；没有反例时在 proposed_change 写下一步怎样检验。
- evidence 每个样本给 id、match（对局或实验名）、ref、kind（support 或 counter），本局样本另给 branch 和 point。
- status 只能是 candidate。确认需要至少两个支持样本且多于反例，由复盘之后的修订完成。
- 随机结果占主因的那次失败不能作为反例样本，也不能作为支持样本。

合格答复见 [examples/lesson-good.json](examples/lesson-good.json)。反例见 [examples/lesson-bad.json](examples/lesson-bad.json)：一个样本就写成已确认、把经验写成对规则的改写、带规则覆盖字段。

检查并入库：

```powershell
python -B review/cli.py check lesson 草稿.json
python -B review/cli.py lesson LESSONS.sqlite add 草稿.json --by review --reason "T1 复盘"
```
