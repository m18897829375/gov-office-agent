# evalbench — 评测器对比试验环境

GPU: NVIDIA GeForce RTX 3090 (49152 MiB) · 容器: autodl-container-614f4ba3ed-3999131a
建立时间: 2026-11-29

## venv

- 路径: `/root/autodl-tmp/venvs/evalbench`
- 解释器: Python 3.12.3（由 `/root/miniconda3/bin/python -m venv` 创建，与 base conda 完全隔离）
- 磁盘占用: 约 1.2 GB

## 已安装关键包

| 包 | 版本 |
|---|---|
| deepeval | 4.3.6 |
| ragas | 0.4.4 |
| ranx | 0.3.21 |
| pandas | 3.1.1 |
| openai | 3.60.0 |
| datasets | 5.0.1 |
| numpy | 2.5.5 |
| pydantic | 2.14.4 |

pip 索引: `https://pypi.tuna.tsinghua.edu.cn/simple`
（容器默认的阿里云镜像 `http://mirrors.aliyun.com/pypi/simple` 对本机全部包返回 403，不可用）

## 数据布局

```
/root/autodl-tmp/evalbench/
├── data/
│   ├── eval-gold-verdicts.jsonl      # 40 条定标金标
│   ├── s1-v1/           9 × <id>.md
│   ├── s2-v1/           7 × <id>.md
│   ├── s2-v1.1/         8 × <id>.md
│   ├── agent-s3-v1/     4 × <id>.md
│   ├── agent-s3-v2/     6 × <id>.md
│   ├── agent-s3-v3/     2 × <id>.md
│   └── agent-s3-v4/     4 × <id>.md   # 合计 40
├── meta/
│   ├── _evalbench_bundle.json        # 40 条 id+run→output.md 聚合包（本地构建后上传）
│   └── _local_md5.txt                # 40 文件 md5 清单，服务器端校验 40/40 OK
└── scripts/
    ├── _unpack_evalbench.py          # 解包 bundle 到 data/<run>/<id>.md
    ├── _deepseek_spike.py            # DeepSeek API 连通性/延迟探测
    └── _verify_evalbench.py          # 导入+版本+数据清单+3 次调用综合验证
```

## 用法

```bash
/root/autodl-tmp/venvs/evalbench/bin/python -V
/root/autodl-tmp/venvs/evalbench/bin/pip list | grep -E "deepeval|ragas|ranx"
```

## 安全约定

- **API key 只经环境变量传入**，不落盘：
  `DEEPSEEK_API_KEY=... /root/autodl-tmp/venvs/evalbench/bin/python scripts/_deepseek_spike.py`
- 已扫描 `/root/autodl-tmp/`、`/root/.bash_history`、`/root/.config`：无 key 泄漏。
- 未改动 base conda（`/root/miniconda3` 中无 deepeval/ragas/ranx），未改动 vLLM 进程
  （PID 2409，`--served-model-name moe-a3b`，port 6017，Qwen3-30B-A3B-2507-AWQ）。
