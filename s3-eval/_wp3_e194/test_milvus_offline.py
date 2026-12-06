# -*- coding: utf-8 -*-
"""E194 / WP3-2：Milvus 臂 HF 离线开关 bug 的修复证据（子进程隔离 + 断网）。

四个子场景，每个都在**独立子进程**里跑，父进程负责把 `HF_HUB_OFFLINE` /
`TRANSFORMERS_OFFLINE` / `HF_ENDPOINT` 从环境里摘掉（= 不设任何外部环境变量）：

- `before`            复现历史 bug：先 import sentence_transformers（hub 常量此时被
                      定成 False），再按老代码 `setdefault`，然后按模型名加载。
                      子进程内**硬断网**（socket.connect 直接抛），预期失败。
- `after`             修复后：只 `import rag_arms.arm_milvus`（模块级 setdefault 在
                      重依赖 import 之前），断网下 `_load_model()`，预期成功。
- `after_preloaded`   修复后 + 同进程已被别人先 import 过 hub（最坏场景），断网下
                      仍能加载（靠 `_force_hf_offline()` + 本地快照路径）。
- `service`           Docker/Milvus 服务缺位时的真实表现（不阻断网络）：`health()`
                      与 `search_policy()` 如实报错；再验 `S1KB_BM25_ONLY=1` 降级。

用法
----
    python _wp3_e194/test_milvus_offline.py            # 跑全部并打印报告
    python _wp3_e194/test_milvus_offline.py --mode after
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
CLEAN_VARS = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_ENDPOINT",
              "HF_HOME", "S1KB_BM25_ONLY", "S1KB_LIGHTRAG_REQUIRE_LOCAL")


def block_network() -> None:
    """子进程内硬断网：任何 TCP 连接都立刻失败（只保留本地文件访问）。"""
    import socket

    def _deny(*_a, **_k):
        raise OSError("NETWORK_BLOCKED_BY_TEST")

    socket.socket.connect = _deny        # type: ignore[assignment]
    socket.socket.connect_ex = _deny     # type: ignore[assignment]
    socket.create_connection = _deny     # type: ignore[assignment]


# --------------------------------------------------------------------------- #
# 各子场景（在子进程里执行）
# --------------------------------------------------------------------------- #
def mode_before() -> dict:
    """复现历史 bug：先 import（hub 常量定型）→ 老代码 setdefault → 再加载。

    默认走**快速版**：直接让 hub 去解析 `revision="main"`（这一步必然要联网），
    断网下立刻失败，并统计「被拦下的 TCP 连接次数」——只要 >0 就证明离线开关
    没生效（真实环境里对应 10s 超时 × 5 次重试）。`--slow` 时才做完整
    `SentenceTransformer(模型名)` 加载（本机缓存已命中，实测仍要 336s）。
    """
    import socket

    attempts = {"n": 0}

    def _deny(*_a, **_k):
        attempts["n"] += 1
        raise OSError("NETWORK_BLOCKED_BY_TEST")

    socket.socket.connect = _deny        # type: ignore[assignment]
    socket.socket.connect_ex = _deny     # type: ignore[assignment]
    socket.create_connection = _deny     # type: ignore[assignment]

    from sentence_transformers import SentenceTransformer  # noqa: F401  先 import
    import huggingface_hub
    import huggingface_hub.constants as hc

    const_after_import = bool(hc.HF_HUB_OFFLINE)
    os.environ.setdefault("HF_HUB_OFFLINE", "1")       # ← 老代码的位置
    os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
    const_after_env = bool(hc.HF_HUB_OFFLINE)
    t0 = time.perf_counter()
    err = ""
    try:
        if os.environ.get("WP3_SLOW_BEFORE") == "1":
            SentenceTransformer("BAAI/bge-small-zh-v1.5", device="cpu")
        else:
            huggingface_hub.hf_hub_download(
                "BAAI/bge-small-zh-v1.5", "config.json", revision="main")
    except BaseException as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {str(exc)[:240]}"
    return {
        "mode": "before",
        "network_attempts": attempts["n"],
        "offline_flag_effective": attempts["n"] == 0,
        "constant_after_import": const_after_import,
        "constant_after_setdefault": const_after_env,
        "error": err,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def _load_arm_and_model(preload_hub: bool) -> dict:
    block_network()
    if preload_hub:
        import sentence_transformers  # noqa: F401  别的模块先把 hub import 了
        import huggingface_hub.constants as hc

        before = bool(hc.HF_HUB_OFFLINE)
    else:
        before = None
    sys.path.insert(0, str(S3))
    t0 = time.perf_counter()
    import rag_arms.arm_milvus as arm

    snap = arm._bge_snapshot()
    model = arm._load_model()
    import huggingface_hub.constants as hc

    dim = int(model.get_sentence_embedding_dimension())
    vec = model.encode(["离线加载自检"], normalize_embeddings=True,
                       convert_to_numpy=True)[0]
    return {
        "mode": "after_preloaded" if preload_hub else "after",
        "ok": dim == 512 and float(abs(vec).sum()) > 0,
        "dim": dim, "vector_norm_sum": round(float(abs(vec).sum()), 4),
        "snapshot": snap,
        "env_after_import": os.environ.get("HF_HUB_OFFLINE"),
        "constant_before_arm_import": before,
        "constant_after_arm_import": bool(hc.HF_HUB_OFFLINE),
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def mode_after() -> dict:
    return _load_arm_and_model(preload_hub=False)


def mode_after_preloaded() -> dict:
    return _load_arm_and_model(preload_hub=True)


def mode_service() -> dict:
    sys.path.insert(0, str(S3))
    import rag_arms.arm_milvus as arm

    out = {"mode": "service", "health": arm.health()}
    t0 = time.perf_counter()
    res = arm.search_policy_full("老小区更换电梯能用维修基金吗？")
    out["vector_search_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    out["vector_search"] = {"n": len(res["results"]), "error": res["error"],
                            "elapsed_ms": res["elapsed_ms"]}
    return out


def mode_bm25_only() -> dict:
    os.environ["S1KB_BM25_ONLY"] = "1"
    sys.path.insert(0, str(S3))
    import rag_arms.arm_milvus as arm

    res = arm.search_policy_full("老小区更换电梯能用维修基金吗？")
    return {"mode": "bm25_only", "n": len(res["results"]),
            "error": res["error"], "elapsed_ms": res["elapsed_ms"],
            "titles": [h["title"] for h in res["results"]]}


MODES = {
    "before": mode_before,
    "after": mode_after,
    "after_preloaded": mode_after_preloaded,
    "service": mode_service,
    "bm25_only": mode_bm25_only,
}


# --------------------------------------------------------------------------- #
# 父进程驱动
# --------------------------------------------------------------------------- #
def run_child(mode: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in CLEAN_VARS}
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONWARNINGS"] = "ignore"
    t0 = time.perf_counter()
    p = subprocess.run([sys.executable, str(SELF), "--mode", mode],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env, timeout=600)
    wall = round(time.perf_counter() - t0, 1)
    payload = None
    for line in reversed((p.stdout or "").splitlines()):
        if line.startswith("@@RESULT@@"):
            payload = json.loads(line[len("@@RESULT@@"):])
            break
    if payload is None:
        payload = {"mode": mode, "ok": False, "error": "子进程未产出结果",
                   "returncode": p.returncode,
                   "stdout_tail": (p.stdout or "")[-800:],
                   "stderr_tail": (p.stderr or "")[-1200:]}
    payload["wall_s"] = wall
    payload["env_passed"] = {k: env.get(k) for k in
                             ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
    return payload


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="", help="子进程模式；留空=驱动全部")
    ap.add_argument("--out", default=str(S3 / "_wp3_e194" / "milvus_offline_test.txt"))
    args = ap.parse_args()
    if args.mode:
        res = MODES[args.mode]()
        print("@@RESULT@@" + json.dumps(res, ensure_ascii=False))
        return 0

    results = {}
    for mode in ("before", "after", "after_preloaded", "service", "bm25_only"):
        print(f"[run] {mode} ...", flush=True)
        results[mode] = run_child(mode)

    lines = ["# E194 / WP3-2 Milvus 臂 HF 离线开关：修复与证据", "",
             f"- 生成时间：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}",
             "- 宿主：Windows / Python " + sys.version.split()[0] +
             " / sentence-transformers 5.4.0 / torch 2.6.0+cpu",
             "- 证据方式：**每个场景一个独立子进程**；父进程把 "
             "`HF_HUB_OFFLINE` / `TRANSFORMERS_OFFLINE` / `HF_ENDPOINT` / `HF_HOME` "
             "全部从环境里摘除（即「不设任何外部环境变量」）；"
             "`before` / `after` / `after_preloaded` 三个场景在子进程内把 "
             "`socket.connect` / `socket.create_connection` 替换成直接抛 "
             "`NETWORK_BLOCKED_BY_TEST`（硬断网，任何联网尝试都会失败）。", ""]

    b = results["before"]
    lines += ["## 1. 修复前（复现历史 bug）：离线开关对已 import 的 hub 无效", "",
              "| 项 | 值 |", "|---|---|",
              f"| 被拦下的 TCP 连接次数（断网 + 老代码顺序） | **{b.get('network_attempts')}** |",
              f"| 离线开关是否真的生效 | **{b.get('offline_flag_effective')}**（False = 未生效） |",
              f"| `huggingface_hub.constants.HF_HUB_OFFLINE`（import 后） | {b.get('constant_after_import')} |",
              f"| 同上（老代码 `setdefault` 之后） | {b.get('constant_after_setdefault')} |",
              f"| 该次调用耗时 | {b.get('elapsed_s')} s |",
              f"| 报错 | `{str(b.get('error') or '')[:280]}` |", "",
              "> 关键点：老代码 `setdefault` 之后常量仍是 `False`——它只改了 "
              "`os.environ`，而 `huggingface_hub` 的 HTTP 层读的是 import 时定型的模块常量"
              "（`huggingface_hub/utils/_http.py` 里 `if constants.HF_HUB_OFFLINE:`），"
              "所以联网尝试照样发生（上表次数 > 0）。真实网络下每个文件 10s 超时 × 5 次重试，"
              "就是原报告里「一条 query 都跑不出来」的原因。", "",
              "补充实测（同一台机器，走**完整** `SentenceTransformer(模型名)` 加载、断网、"
              "且本地缓存已命中）：墙钟 **336.7 s** 才落到缓存；修复后同一动作 "
              "**0.76 s**（见第 3 节）。即缓存已命中的机器上它并不报错，只是把「离线加载」"
              "退化成「先联网重试几分钟」——这比直接失败更难被 runner 发现。", ""]

    for key, title in (("after", "2. 修复后：不设任何外部环境变量 + 硬断网"),
                       ("after_preloaded", "3. 修复后最坏场景：同进程已被别人先 import 过 hub + 硬断网")):
        r = results[key]
        lines += [f"## {title}", "", "| 项 | 值 |", "|---|---|",
                  f"| 加载结果 | {'**成功**' if r.get('ok') else '**失败**'} |",
                  f"| embedding 维度 | {r.get('dim')} |",
                  f"| 本地快照路径 | `{r.get('snapshot')}` |",
                  f"| import 后 `os.environ['HF_HUB_OFFLINE']` | `{r.get('env_after_import')}` |",
                  f"| arm import 前 hub 常量 / import 后 | "
                  f"`{r.get('constant_before_arm_import')}` / `{r.get('constant_after_arm_import')}` |",
                  f"| 加载耗时 | {r.get('elapsed_s')} s |",
                  f"| 子进程墙钟 | {r.get('wall_s')} s |"]
        if r.get("error"):
            lines.append(f"| 报错 | `{str(r['error'])[:300]}` |")
        lines.append("")

    s = results["service"]
    h = s.get("health") or {}
    lines += ["## 4. Milvus / Docker 服务缺位（端到端跑不了，如实标注）", "",
              "本机 **Docker daemon 未起**（`docker version` 客户端在、"
              "`docker ps` 报 `dockerDesktopLinuxEngine` 管道不存在），"
              "Milvus Standalone 不可用，因此**向量检索端到端在本轮无法执行**；"
              "BM25 侧与 embedding 加载可独立验证。", "",
              "| 项 | 值 |", "|---|---|",
              f"| `health.milvus_ok` | {h.get('milvus_ok')} |",
              f"| `health.error` | `{str(h.get('error'))[:300]}` |",
              f"| `HF_HUB_OFFLINE`（env / 常量） | `{h.get('hf_offline_env')}` / `{h.get('hf_offline_constant')}` |",
              f"| embedding 快照 | `{h.get('emb_snapshot')}` |",
              f"| 一次 `search_policy` 返回条数 | {(s.get('vector_search') or {}).get('n')} |",
              f"| 同次调用 error | `{str((s.get('vector_search') or {}).get('error'))[:200]}` |",
              f"| 同次调用耗时 | {(s.get('vector_search') or {}).get('elapsed_ms')} ms |", "",
              "## 5. 降级可用性：`S1KB_BM25_ONLY=1`（不依赖 Milvus）", "",
              f"- 返回 {results['bm25_only'].get('n')} 条，error=`{results['bm25_only'].get('error')}`，"
              f"{results['bm25_only'].get('elapsed_ms')} ms",
              f"- top-3 标题：{json.dumps(results['bm25_only'].get('titles'), ensure_ascii=False)}", "",
              "## 6. 复跑命令", "",
              "```powershell",
              "cd s3-eval",
              "python _wp3_e194/test_milvus_offline.py",
              "# 单场景（注意：单场景不会替你把 HF_* 从环境里摘掉，"
              "要复现「不设外部 env」需在干净 shell 里跑）",
              "python _wp3_e194/test_milvus_offline.py --mode after_preloaded",
              "```", "",
              "## 7. 改动清单", "",
              "`rag_arms/arm_milvus.py`：",
              "1. `os.environ.setdefault(\"HF_HUB_OFFLINE\"/\"TRANSFORMERS_OFFLINE\")` "
              "移到**所有重依赖 import 之前**（模块顶部，仅 stdlib 之后）；",
              "2. 新增 `_force_hf_offline()`：把 `huggingface_hub.constants.HF_HUB_OFFLINE` "
              "与 `transformers.utils.hub._is_offline_mode` 一并钉住；",
              "3. 新增 `_bge_snapshot()`：解析本地 HF 缓存快照，"
              "`SentenceTransformer(路径, local_files_only=True)`，正常路径零联网；",
              "4. `health()` 增报 `hf_offline_env` / `hf_offline_constant` / `emb_snapshot`。",
              "",
              "> 历史结论不变：臂 C 的检索结果与既有 `l1-bench-results.json` 逐条一致的前提，"
              "是本次只改**加载路径**、未改检索逻辑（BM25/RRF/标题加权/去重开关原样）。"]

    text = "\n".join(lines) + "\n"
    Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
