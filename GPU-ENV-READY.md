# GPU 实验环境已就绪（2026-12-05，westd:21641）

> 供 Codex / 其他 agent 直接读取。本文件由 DSH 在环境配置完成后写入。

## 连接参数

```text
SSH          ssh -i ~/.ssh/autodl_3090 -p 21641 root@connect.westd.seetacloud.com
模型服务      http://127.0.0.1:6017/v1        model = moe-a3b
              contextWindow 65536 / maxTokens 8192 / tool-call-parser hermes
Pacer（可选）  http://127.0.0.1:6020/v1        （本地 6020，转发到 6017）
```

远端：容器 `autodl-container-d56wh1f4uf-90ef46f9`，单卡 RTX 3090 48G，驱动 595.71.05，宿主 nvcc 11.8，
vLLM 0.31.0 / torch 2.13.0+cu130（cuda 13.0）/ transformers 5.17.0，KV 池 278,000 tokens（4.24x）。

## 已验收

| 项 | 结果 |
|---|---|
| `/health` | 200 |
| `/v1/models` | `moe-a3b`，max_model_len 65536 |
| 启动 flag | 14 条全在（含 `--scheduling-policy priority`、无 `--enable-eager`、`max-num-seqs 16`） |
| kernel 选路 | FLASH_ATTN + FlashAttention v2 + MarlinLinearKernel(WNA16) + FlashInfer sampler |
| KV 池 | 278,000 tokens / 4.24x |
| A3 五文档冒烟 | 24 调用 / 25 步 / 21.2 s / 5–5 文档 / validate 5/5 ok / finish=complete / 0 工具错误 |
| Pacer | `/readyz` 200，`effective_max_in_flight=16` |

## 怎么用

```powershell
# Codex 侧可直接把任务丢给 DSH（沿用既有桥）
$launcher = Join-Path $env:LOCALAPPDATA 'Codex\DSH\Invoke-Dsh.ps1'
$answer = & $launcher -Task "…"
```

或直接对 6017 发 OpenAI 兼容请求（`model` 固定 `moe-a3b`）。

## 断线重连（服务不常驻）

```powershell
ssh -i ~/.ssh/autodl_3090 -p 21641 root@connect.westd.seetacloud.com "bash /root/autodl-tmp/scripts/start_moe.sh"
cmd /c "C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261205\start_tunnel_6017.cmd"
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\ASUS\Desktop\agent开发项目\_envsetup-20261205\start_pacer.ps1"
```

细节与证据：`_envsetup-20261205/`（日志 `experiment-log.md` E230）。
