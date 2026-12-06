# BLOCKED — 已解除（2026-11-30 19:12 软件栈装完；19:17:59 引擎 `/health` 200）

> 本文件原先记录「vLLM 软件栈没装完 ⇒ 引擎起不来」。**该阻塞已于 19:12:02 解除**
> （lead 的串行安装器 `install2.sh`，`INSTALL_RC=0`，日志 `/root/autodl-tmp/logs/uv2.log`）。
> 保留本文件作为事故与解法的记录，当前状态见 `ENV-SETUP-2026-11-30.md`。

## 1. 解除后的实测状态

| 项 | 值 |
|---|---|
| Python | **3.12.16**（`/root/miniconda3/envs/vllm`） |
| torch | **2.13.0+cu130**，`torch.version.cuda=13.0`，**`cuda.is_available=True`**，capability `(8,6)` |
| vllm | **0.31.0** |
| transformers | **5.17.0** |
| 其它 | triton 3.7.1 / flashinfer-python 0.7.0.post1 / compressed-tensors 0.17.0 / numpy 2.3.5；**200 个包** |
| `pip check` | **No broken requirements found.**（无半装残留，无需 `--force-reinstall`） |
| 引擎 | pid **13088**，`moe-a3b` @ `0.0.0.0:6017`，`/health` **200**；`STARTED_AT 19:14:34 → READY 19:17:59`（**205 s**） |
| JIT 分支 | **`venv-cu13-fallback`**（宿主 nvcc 只有 11.8；由 pip cu13 nvcc 现场编译 sampling kernel） |

## 2. 原阻塞链（保留，供复盘）

1. 三个版本**一直可下载**（`logs/probe_pkgs.log`）：aliyun 有 `vllm-0.31.0`、`torch-2.13.0`、
   `transformers-5.17.0`；`download.pytorch.org/whl/cu130` 有 `torch-2.13.0+cu130`。**从未换版本冒充等价。**
2. 真正的卡点是**吞吐**：pip 单连接 **1.29 MB/s**，且 `pypi.nvidia.com` 上的 `nvidia-cudnn-cu13`（366 MB）
   **冻在 256,901,204 B 超过 3 min**；uv 对无 PEP 658 的索引解析阶段 10 分钟只推进 27 MB。
3. 期间发生**两个包管理器并发写同一个 env** 的事故（我的过失：`uv_install.sh` 与 `pip_install2.sh` 同时在跑），
   被 lead 于 18:47 kill，随后由 lead 串行接管。
4. **解法**：`uv pip install --find-links https://mirrors.aliyun.com/pytorch-wheels/cu130
   torch==2.13.0+cu130 vllm==0.31.0 transformers==5.17.0` —— 阿里云 pytorch wheels 镜像
   （HTTP 200 + Range 206），27 MB → 6.7 GB 一口气下完，`INSTALL_RC=0`。

## 3. 解除后的验收（全部已跑）

见 `ENV-SETUP-2026-11-30.md` §4：
health 200 / cmdline 14 flag 全 PASS / KV 池 **278,000 tokens 4.24x**（与基线逐位相同）/
三条主 kernel 选路逐字相同 / Pacer 6020 `/readyz` 200 `effective_max_in_flight=16` /
A3 `a3-19130-01` 5/5 文档 + validate 5/5 + finish complete + 0 错误 / 口令扫盘 0 命中。

**锚点也已通过**：第一版锚点（19:18–19:25）因另一子代理同一时段在同一 6017 上跑了 71 条 S3 推理
（19:18:24–19:28:57）而**作废**；独占窗口重测 3 轮（19:30:35–19:34:33）后，**21 个数字里 20 个 ≤2.4%**，
唯一超线项 c8 TTFT p95（r1 +35.39% / r2 +0.89% / r3 −4.77%）判 n=24 尾部噪声；
**六格前缀命中率全部 99.8496%（191,232/191,520），与 E99/E100/E117/E125 逐位相同**。
详见 `evidence/anchors.md`。**WP0 全部验收项通过（环境等价 ✅）。**
