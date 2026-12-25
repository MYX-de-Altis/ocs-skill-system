# OCS 本地向量服务

当前项目已安装 [Qwen3-Embedding-0.6B Q8_0](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/tree/370f27d7550e0def9b39c1f16d3fbaa13aa67728) 和 [llama.cpp b13710](https://github.com/ggml-org/llama.cpp/releases/tag/b13710) Windows CPU 版。模型、程序、日志、密钥和向量库均留在主项目 embedding/local，不进入技能包。模型 SHA256 为 06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439。运行时压缩包 SHA256 为 bcb60afc6f5d6ef4bb534fc150429d91862a2d1596aa6a7994a03464664593b8。

从 web_battle 运行以下 PowerShell 命令。服务使用本地进程，重启电脑后需重新 start。没有注册开机任务。端口限 127.0.0.1:17983，接口为 /v1/embeddings，使用 local/service.key 作为 Bearer 凭据。其他工作区可将 OCS_EMBED_HOME 指向同一台机器的该 local 目录。OCS_EMBED_DISABLE=1 禁用本地客户端。

```powershell
.\ocs-decision-harness\embedding\service.ps1 start
.\ocs-decision-harness\embedding\service.ps1 status
python -B ocs-decision-harness/memory/cli.py recall ocs-decision-harness/memory/local/demo.sqlite "守方还有什么没决定" --limit 3
python -B ocs-decision-harness/memory/cli.py search "哪些货物可以空运" --source zh --semantic hybrid --limit 3
python -B ocs-decision-harness/embedding/benchmark.py
# 需要关闭时运行
.\ocs-decision-harness\embedding\service.ps1 stop
```

## 调用与边界

- 使用 last pooling 和 L2 归一化，1024 维。以文本和模型版本的 SHA256 缓存 float32，数据库不保存源文本。向量也属于本地敏感数据。密钥、向量库、日志请勿共享。第一次跨库搜索会分批编码尚未索引的条款，之后复用缓存。
- semantic_cache.backend 默认 auto，优先显式预计算向量，再查询本地缓存或服务，失败回到概念词表。qwen 要求本地 Qwen 向量可用，concept 强制词表。模型空间分别比对。已有旧决策不自动迁移，新的有效提案才会写入新空间。
- Qwen 缓存候选默认阈值 0.77，完整识别且顺序相同的中英文同义短语可按概念命中。显式 threshold 会覆盖上述策略。核对方向、数量、否定、城市和编号后仅供模型复核。复核和最终核算为独立步骤。
- recall 检索当前版本的有效可见记录标题和结构化内容开头，规划上下文至多增加三条关联提示，执行不扩展。search 检索可拆分条款的主题与正文前 160 字符。auto 优先条号、已知主题及原文，补充混合建议。only 为纯向量，hybrid 加术语和标题分，off 为原有查询。cosine 表示相似度，rank_score 可能大于 1。精确条号与正式 resolve 优先，检索建议没有改变规则的权力。无分节的图表仍用原文检索。
- 在独立安装的技能中通过 OCS_RULE_INDEX 指定本机 rules.json.gz。基准脚本只放在主项目，使用项目桥头初设、memory-design/example、实际本地规则索引和人工编写的查询，写入 benchmark-results.json。benchmark-baseline.json 为首轮数据，benchmark-before-fixes.json 保留新增查询首次运行的结果。分数衡量候选查回，不能直接推算模型批准比例或 token 节省。
