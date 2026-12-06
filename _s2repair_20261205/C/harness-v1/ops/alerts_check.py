#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-03 ③ 红线告警常态化：三条可观测红线 + 四条引擎层红线 → 文件 sink（+ 可选 webhook）。

七条红线（前三条复用 `obs/alerts.py`，语义**不改**）
---------------------------------------------------
可观测层（`obs/alerts.py` 原样调用，不重写判据）：

1. `duplicate_side_effects` —— 同 `(trace_id, 幂等键)` 的 tool span >1 次且无一次 `dedup_hit`；
2. `verify_chain` —— control / review 两条链 `verify_chain()` 任一为 False；
3. `forward_stalls` —— DSH run `exit_code!=0` / `timed_out` / 事件流无 `final`。

引擎层（本文件新增，阈值读 `ops/capacity.yaml` 的 `alerts:`，不硬编码）：

4. `waiting_sustained` —— `waiting>0` 连续 ≥ 阈值秒（默认 5 s，与 Pacer `forward_stall` 同值）；
5. `preemption_growth` —— 窗口内 `preemptions_total` 增长 > 阈值（默认 0，抢占=KV 已在打架）；
6. `kv_cache_saturation` —— `kv_cache_usage_perc` 峰值 > 阈值（默认 0.80，与 Pacer `kv_high` 同值）；
7. `ttft_p95` —— TTFT p95 > 阈值（默认 5000 ms，比 SLO p95 3400 ms 松，避免健康态误报）。

三件事必须做到，否则"告警常态化"只是句口号
--------------------------------------------
- **落盘**：每条告警写成一行 JSON 进 sink 文件（`_wp11_ops/alerts/alerts-<date>.jsonl`），
  带 `fired_at / name / source / severity / value / threshold / dedup_key / suppressed`。
- **去重窗口**：同一条件在 `--dedup-window`（默认 300 s）内重复触发**不再外发**，
  但**仍然落一条 `suppressed=true` 并累加 `occurrences`** —— 静默丢掉重复告警会让
  "这件事发生了 500 次"变成"发生过 1 次"，是另一种失真。
- **dry-run 可验**：`--dry-run` 用构造的假事件把 sink、去重窗口、occurrences 累加全跑一遍，
  并断言落盘条数与去重条数都对得上。**这条路径不需要真实引擎、不连远端。**

webhook 纪律
------------
只读环境变量 `OPS_ALERT_WEBHOOK`（以及可选的 `OPS_ALERT_WEBHOOK_TOKEN`），
**代码里没有任何 URL/key 字面量**，落盘时只记 `webhook_env_present: true/false`
与目标 host 的 sha256 前 8 位，绝不把整条 URL 写进证据文件。

用法::

    python ops/alerts_check.py --dry-run --out .../alerts-dryrun.json
    python ops/alerts_check.py --db obs/obs-dsh.db --report obs/ingest-report.json \
        --run-dir runs/e2e/c5-real-003 --engine-metrics <快照.jsonl>
    python ops/alerts_check.py --dry-run --json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
DEFAULT_SINK_DIR = ROOT / "_wp11_ops" / "alerts"
DEFAULT_CAPACITY = ROOT / "ops" / "capacity.yaml"
WEBHOOK_ENV = "OPS_ALERT_WEBHOOK"
WEBHOOK_TOKEN_ENV = "OPS_ALERT_WEBHOOK_TOKEN"

#: 可观测层三条（顺序即 `obs.alerts.ALERT_ORDER`）
OBS_LINES = ("duplicate_side_effects", "verify_chain", "forward_stalls")
#: 引擎层四条（本文件定义）
ENGINE_LINES = ("waiting_sustained", "preemption_growth", "kv_cache_saturation", "ttft_p95")


def _now() -> datetime:
    return datetime.now().astimezone()


def _iso(moment: datetime | None = None) -> str:
    return (moment or _now()).isoformat(timespec="microseconds")


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 阈值
# ---------------------------------------------------------------------------


def load_thresholds(path: Path = DEFAULT_CAPACITY) -> dict[str, Any]:
    """读 `capacity.yaml` 的 `alerts:` 段；缺文件用兜底默认值但**标记来源**。"""
    defaults = {
        "waiting_sustained_seconds": 5,
        "preemption_growth_max": 0,
        "kv_cache_high": 0.80,
        "ttft_p95_ms": 5000,
    }
    if not path.is_file():
        return {**defaults, "source": "fallback(default)", "path": None}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    alerts = {**defaults, **(data.get("alerts") or {})}
    alerts["source"] = "capacity.yaml"
    alerts["path"] = str(path).replace("\\", "/")
    return alerts


# ---------------------------------------------------------------------------
# 引擎层红线
# ---------------------------------------------------------------------------


def parse_engine_metrics(path: Path) -> list[dict[str, Any]]:
    """读引擎指标快照。支持两种形状（按内容嗅探，不看后缀）：

    - **JSONL**：每行一个快照 `{ts, waiting, running, kv_cache_usage_perc,
      ttft_p95_ms, preemptions_total}`（`ts` 可为 ISO 字符串或 epoch 秒）；
    - **Prometheus 文本**（`curl /metrics` 的原始输出）：按时间顺序把每个
      `# TYPE` 之前的样本攒成一个快照；没有时间戳，用文件 mtime 递减 1 s 兜底并
      在 evidence 里标明 `ts_synthetic=true`（不伪造"真实时间"）。
    """
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8", errors="replace")
    if "vllm:" in text or text.lstrip().startswith("#"):
        return _parse_prom(text, path)
    rows: list[dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, Mapping):
            rows.append(_normalize_sample(dict(row)))
    return rows


def _normalize_sample(row: dict[str, Any]) -> dict[str, Any]:
    ts = row.get("ts") or row.get("timestamp")
    if isinstance(ts, (int, float)):
        ts = datetime.fromtimestamp(float(ts)).astimezone().isoformat(timespec="seconds")
    row["ts"] = ts or None
    return row


_PROM_KEYS = {
    "vllm:num_requests_waiting": "waiting",
    "vllm:num_requests_running": "running",
    "vllm:gpu_cache_usage_perc": "kv_cache_usage_perc",
    "vllm:kv_cache_usage_perc": "kv_cache_usage_perc",
    "vllm:num_preemptions_total": "preemptions_total",
    "vllm:time_to_first_token_seconds": "ttft_s",
}


def _parse_prom(text: str, path: Path) -> list[dict[str, Any]]:
    """把 Prometheus 文本按"块"解析成一个快照。

    真实 `/metrics` 是累计/直方图混合，这里只取告警需要的四个量：
    waiting / running / kv_cache_usage_perc / preemptions_total，
    以及 `vllm:time_to_first_token_seconds` 的 `_sum`/`_count` 估均值（仅作参考，
    p95 需由调用方提供 JSONL 快照——从 Prometheus 文本算分位数是错的，不在这里假装能算）。
    """
    sample: dict[str, Any] = {}
    ttft_sum = ttft_count = 0.0
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.rsplit(" ", 1)
        if len(parts) != 2:
            continue
        key, value = parts[0], parts[1]
        try:
            number = float(value)
        except ValueError:
            continue
        base = key.split("{", 1)[0]
        if base.endswith("_sum") and "time_to_first_token" in base:
            ttft_sum = number
        elif base.endswith("_count") and "time_to_first_token" in base:
            ttft_count = number
        elif base in _PROM_KEYS:
            sample[_PROM_KEYS[base]] = number
    if ttft_count > 0:
        sample["ttft_mean_ms"] = round(ttft_sum / ttft_count * 1000.0, 2)
    sample["ts"] = datetime.fromtimestamp(path.stat().st_mtime).astimezone().isoformat(
        timespec="seconds")
    sample["ts_synthetic"] = True
    sample["note"] = "由 Prometheus 文本解析；p95 无法从直方图文本可靠还原"
    return [sample] if sample else []


def _parse_ts(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def samples_from_latency_meta(directory: Path) -> list[dict[str, Any]]:
    """把 `eval/latency/*/meta.json` 里**现场采到**的 vLLM `/metrics` 转成引擎样本。

    这是真实本地证据（`run_latency_eval.read_metrics()` 的产物），不是构造数据；
    但它只采了 `running / waiting` 两项，所以：
    - `waiting_sustained` 能判；
    - `preemption_growth` / `kv_cache_saturation` / `ttft_p95` 会因为字段缺失各自 SKIP
      —— 这正是想要的诚实结果（那份数据本来就没采这些）。
    """
    if not directory.is_dir():
        return []
    samples: list[dict[str, Any]] = []
    for meta_path in sorted(directory.glob("*/meta.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for phase, key in (("before", "metrics_before"), ("after", "metrics_after")):
            metrics = meta.get(key) or {}
            ts = meta.get("collected_at") if phase == "before" else meta.get("finished_at")
            if not metrics:
                continue
            samples.append({
                "ts": ts,
                "waiting": metrics.get("waiting"),
                "running": metrics.get("running"),
                "kv_cache_usage_perc": metrics.get("kv_cache_usage_perc"
                                                  if "kv_cache_usage_perc" in metrics
                                                  else "kv_cache_usage"),
                "source": f"{meta_path.parent.name}/{phase}",
            })
    return samples


def _has(samples: list[dict[str, Any]], field: str) -> bool:
    return any(row.get(field) is not None for row in samples)


def _skipped(name: str, field: str) -> dict[str, Any]:
    return {"name": name, "ok": True, "skipped": True, "value": 0,
            "threshold": "no field", "source": "engine",
            "evidence": {"skipped": f"samples 里没有 {field}",
                         "note": "SKIP 不等于 PASS：字段缺失说明这次没检查到这条红线。"}}


def engine_alerts(samples: Iterable[Mapping[str, Any]],
                  thresholds: Mapping[str, Any]) -> list[dict[str, Any]]:
    """四条引擎层红线。

    无样本 → 四条全 SKIP；**某条红线需要的字段全缺 → 那一条单独 SKIP**。
    这条纪律很关键：把"没采到指标"当成 0 会让引擎层永远绿灯，
    而引擎层恰恰是最容易"悄悄变慢但不报错"的地方。
    """
    rows = [dict(row) for row in samples]
    if not rows:
        return [
            {"name": name, "ok": True, "skipped": True, "value": 0,
             "threshold": "no samples", "source": "engine",
             "evidence": {"skipped": "no engine metric samples",
                          "note": "SKIP 不等于 PASS：没有引擎指标样本，这条没检查过。"}}
            for name in ENGINE_LINES
        ]

    times = [_parse_ts(row.get("ts")) for row in rows]
    times = [t for t in times if t is not None]
    span_s = round((max(times) - min(times)).total_seconds(), 2) if len(times) >= 2 else 0.0

    out: list[dict[str, Any]] = []

    # 1) waiting 持续非零
    limit = float(thresholds.get("waiting_sustained_seconds") or 5)
    if not _has(rows, "waiting"):
        out.append(_skipped("waiting_sustained", "waiting"))
    else:
        streak_start: datetime | None = None
        streak_n = 0
        worst = 0.0
        worst_n = 0
        for row in rows:
            waiting = float(row.get("waiting") or 0)
            moment = _parse_ts(row.get("ts"))
            if waiting > 0:
                streak_n += 1
                if streak_start is None:
                    streak_start = moment
                if moment is not None and streak_start is not None:
                    duration = (moment - streak_start).total_seconds()
                    if duration > worst:
                        worst, worst_n = duration, streak_n
            else:
                streak_start, streak_n = None, 0
        # 只有单点样本时，"连续"退化成"连续 N 个样本"，用样本数 × 2 s 做保守估计并标注
        if worst == 0.0 and worst_n >= 2:
            worst = float(worst_n) * 2.0
        out.append({
            "name": "waiting_sustained",
            "ok": worst < limit,
            "value": round(worst, 2),
            "threshold": f"< {limit} s",
            "source": "engine",
            "evidence": {
                "definition": "waiting>0 的连续区间最长持续时间（按样本 ts 计）",
                "samples": len(rows),
                "window_s": span_s,
                "longest_streak_s": round(worst, 2),
                "streak_samples": worst_n,
                "note": "无时间戳的单区间按样本数×2 s 保守估计" if worst_n >= 2 and span_s == 0 else None,
            },
        })

    # 2) 抢占增长
    max_growth = int(thresholds.get("preemption_growth_max") or 0)
    pre = [int(row.get("preemptions_total") or 0) for row in rows
           if row.get("preemptions_total") is not None]
    if not pre:
        out.append(_skipped("preemption_growth", "preemptions_total"))
    else:
        growth = (pre[-1] - pre[0]) if len(pre) >= 2 else 0
        out.append({
            "name": "preemption_growth",
            "ok": growth <= max_growth,
            "value": growth,
            "threshold": f"<= {max_growth}",
            "source": "engine",
            "evidence": {
                "definition": "窗口内 num_preemptions_total 的末值 - 首值",
                "first": pre[0],
                "last": pre[-1],
                "samples_with_counter": len(pre),
            },
        })

    # 3) KV 使用率
    kv_limit = float(thresholds.get("kv_cache_high") or 0.80)
    kvs = [float(row.get("kv_cache_usage_perc") or 0) for row in rows
           if row.get("kv_cache_usage_perc") is not None]
    if not kvs:
        out.append(_skipped("kv_cache_saturation", "kv_cache_usage_perc"))
    else:
        kv_peak = max(kvs)
        out.append({
            "name": "kv_cache_saturation",
            "ok": kv_peak <= kv_limit,
            "value": round(kv_peak, 4),
            "threshold": f"<= {kv_limit}",
            "source": "engine",
            "evidence": {
                "definition": "窗口内 gpu_cache_usage_perc 峰值",
                "samples_with_kv": len(kvs),
                "kv_peak": round(kv_peak, 4),
            },
        })

    # 4) TTFT p95
    ttft_limit = float(thresholds.get("ttft_p95_ms") or 5000)
    ttfts = [float(row.get("ttft_p95_ms") or 0) for row in rows
             if row.get("ttft_p95_ms") is not None]
    if not ttfts:
        out.append(_skipped("ttft_p95", "ttft_p95_ms"))
    else:
        ttft_peak = max(ttfts)
        out.append({
            "name": "ttft_p95",
            "ok": ttft_peak <= ttft_limit,
            "value": round(ttft_peak, 2),
            "threshold": f"<= {ttft_limit} ms",
            "source": "engine",
            "evidence": {
                "definition": "窗口内 ttft_p95_ms 峰值（样本须带 p95；Prometheus 文本只给均值）",
                "samples_with_p95": len(ttfts),
                "ttft_p95_peak_ms": round(ttft_peak, 2),
            },
        })
    # 统一字段：没触发的那几条也要显式 `skipped: False`，
    # 免得调用方用 `alert["skipped"]` 时 KeyError、或者 `.get()` 把缺失当成 SKIP。
    for alert in out:
        alert.setdefault("skipped", False)
    return out


# ---------------------------------------------------------------------------
# 去重键：同一"条件"重复触发才算重复，同一现象的数据变化不算
# ---------------------------------------------------------------------------


def dedup_detail(alert: Mapping[str, Any]) -> Any:
    """提取"条件身份"，故意只用稳定的判别字段（不含路径、时间、计数）。

    用整份 evidence 做键会导致每次数据增长都换键 → 去重永远不生效；
    只用 name 又会让"control 链断了"和"review 链断了"被当成同一件事。
    """
    name = alert.get("name")
    evidence = alert.get("evidence") or {}
    if name == "duplicate_side_effects":
        pairs = evidence.get("duplicate_pairs") or []
        return sorted({f"{p.get('trace_id')}:{p.get('idempotency_key')}" for p in pairs})
    if name == "verify_chain":
        return sorted(evidence.get("failed_chains") or [])
    if name == "forward_stalls":
        return sorted({str(s.get("run")) for s in (evidence.get("stalls") or [])})
    if name == "waiting_sustained":
        return "sustained"
    if name == "preemption_growth":
        return "growth"
    if name == "kv_cache_saturation":
        return "saturation"
    if name == "ttft_p95":
        return "p95"
    return ""


def dedup_key(alert: Mapping[str, Any]) -> str:
    payload = _canonical({
        "name": alert.get("name"),
        "value": alert.get("value"),
        "threshold": alert.get("threshold"),
        "detail": dedup_detail(alert),
    })
    return _sha(payload)[:16]


# ---------------------------------------------------------------------------
# 文件 sink + 去重窗口
# ---------------------------------------------------------------------------


class FileSink:
    """JSONL 告警落盘。文件本身即去重状态（不需要额外 DB）。"""

    def __init__(self, path: Path, *, dedup_window_s: float = 300.0,
                 now: datetime | None = None):
        self.path = path
        self.dedup_window_s = float(dedup_window_s)
        self.now = now
        self._index: dict[str, dict[str, Any]] = {}
        self._loaded = False

    # -- 内部
    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.path.is_file():
            return
        for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = record.get("dedup_key")
            if key:
                self._index[key] = record

    def _last(self, key: str) -> tuple[int, datetime | None]:
        self._load()
        record = self._index.get(key)
        if not record:
            return 0, None
        return int(record.get("occurrences") or 1), _parse_ts(record.get("fired_at"))

    def emit(self, alert: Mapping[str, Any], *, severity: str = "critical",
             dry_run: bool = False, group: str = "") -> dict[str, Any]:
        """把一条告警写进 sink；窗口内重复 → `suppressed=true` 且累加 occurrences。"""
        moment = self.now or _now()
        key = dedup_key(alert)
        occurrences, last_ts = self._last(key)
        suppressed = False
        if last_ts is not None and occurrences > 0:
            elapsed = (moment - last_ts).total_seconds()
            if 0 <= elapsed < self.dedup_window_s:
                suppressed = True
                occurrences += 1
        if not suppressed:
            occurrences = 1
        record = {
            "schema": 1,
            "fired_at": _iso(moment),
            "name": alert.get("name"),
            "group": group or alert.get("source") or "",
            "severity": severity,
            "value": alert.get("value"),
            "threshold": alert.get("threshold"),
            "ok": bool(alert.get("ok")),
            "skipped": bool(alert.get("skipped")),
            "dedup_key": key,
            "dedup_window_s": self.dedup_window_s,
            "suppressed": suppressed,
            "occurrences": occurrences,
            "dry_run": dry_run,
            "evidence": _slim_evidence(alert.get("evidence")),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        self._index[key] = record
        return record


def _slim_evidence(evidence: Any, limit: int = 1200) -> Any:
    """证据不裁剪会撑爆 sink；保留结构化字段，超长按 JSON 截断并标注。"""
    text = _canonical(evidence if evidence is not None else {})
    if len(text) <= limit:
        return json.loads(text)
    return {"truncated": True, "chars": len(text), "head": text[:limit]}


# ---------------------------------------------------------------------------
# webhook（只有环境变量，代码里没有地址）
# ---------------------------------------------------------------------------


def webhook_state() -> dict[str, Any]:
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    token = os.environ.get(WEBHOOK_TOKEN_ENV, "").strip()
    if not url:
        return {"env": WEBHOOK_ENV, "present": False, "host_sha8": None,
                "token_present": bool(token)}
    host = re.sub(r"^[a-zA-Z]+://", "", url).split("/", 1)[0]
    return {"env": WEBHOOK_ENV, "present": True, "host_sha8": _sha(host)[:8],
            "token_present": bool(token)}


def post_webhook(record: Mapping[str, Any], *, timeout: float = 3.0) -> dict[str, Any]:
    """把一条告警 POST 到 `OPS_ALERT_WEBHOOK`。失败只记结果，不抛（告警通道不能拖垮主流程）。"""
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    if not url:
        return {"sent": False, "reason": f"{WEBHOOK_ENV} 未设置"}
    body = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json; charset=utf-8")
    token = os.environ.get(WEBHOOK_TOKEN_ENV, "").strip()
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return {"sent": True, "status": int(getattr(resp, "status", 0) or 0)}
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
        return {"sent": False, "reason": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


def alert_skipped(alert: Mapping[str, Any]) -> bool:
    """判断一条 obs 告警是否其实是 SKIP。

    `obs/alerts.py` 的语义里：
    - `forward_stalls` 缺 run_dir 会写 `evidence.skipped`（好识别）；
    - `verify_chain` **不会**在顶层写 skipped，它只在 `evidence.chains[i].skipped` 里逐链标注，
      顶层 `ok` 保持 True。也就是说"两条链都没找到文件"看起来是 PASS —— 这正是
      "SKIP ≠ PASS" 最容易被误解的地方，所以这里必须把它翻译成 SKIP。
    """
    evidence = alert.get("evidence") or {}
    if evidence.get("skipped"):
        return True
    if alert.get("name") == "verify_chain":
        chains = evidence.get("chains") or []
        skipped = [c for c in chains if c.get("skipped")]
        return bool(chains) and len(skipped) == len(chains)
    return False


def evaluate_all(*, db_path: str | Path | None, report_path: str | Path | None,
                 run_dir: str | Path | None, engine_metrics: str | Path | None,
                 thresholds: Mapping[str, Any],
                 control_audit: str | Path | None = None,
                 review_audit: str | Path | None = None,
                 latency_meta_dir: str | Path | None = None
                 ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 `(alerts, rows)`：alerts 是要送 sink 的告警，rows 是逐条结论。"""
    alerts: list[dict[str, Any]] = []
    rows: list[dict[str, Any]] = []

    if db_path is None:
        for name in OBS_LINES:
            alerts.append({"name": name, "ok": True, "value": 0, "skipped": True,
                           "threshold": "n/a", "source": "obs",
                           "evidence": {"skipped": "no --db"}})
    else:
        from obs.alerts import evaluate as obs_evaluate  # 只读复用，不改语义

        try:
            result = obs_evaluate(db_path=db_path, report_path=report_path, run_dir=run_dir,
                                  control_audit=control_audit, review_audit=review_audit)
        except FileNotFoundError as exc:
            raise SystemExit(f"[alerts] FAIL: {exc}")
        for alert in result["alerts"]:
            alerts.append({**alert, "source": "obs", "skipped": alert_skipped(alert)})

    samples = parse_engine_metrics(Path(engine_metrics)) if engine_metrics else []
    if latency_meta_dir:
        samples.extend(samples_from_latency_meta(Path(latency_meta_dir)))
    alerts.extend(engine_alerts(samples, thresholds))

    for alert in alerts:
        status = SKIP if alert.get("skipped") else (PASS if alert.get("ok") else FAIL)
        evidence = alert.get("evidence") or {}
        why = ""
        if status == SKIP:
            why = str(evidence.get("skipped") or "")
            if not why and evidence.get("chains"):
                missing = [c.get("chain") for c in evidence["chains"] if c.get("skipped")]
                why = f"链文件缺失：{missing}"
        rows.append({"status": status, "name": alert.get("name"),
                     "source": alert.get("source"),
                     "actual": alert.get("value"), "expected": alert.get("threshold"),
                     "value": alert.get("value"), "threshold": alert.get("threshold"),
                     "why_skipped": why})
    return alerts, rows


def dispatch(alerts: Iterable[Mapping[str, Any]], *, sink: FileSink, dry_run: bool,
             group: str = "") -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把所有告警写 sink；OK 的不写（没触发）。返回 `(records, posts)`。"""
    records: list[dict[str, Any]] = []
    posts: list[dict[str, Any]] = []
    for alert in alerts:
        if alert.get("ok") and not alert.get("skipped"):
            continue  # 没触发就不写：sink 是"发生过什么"，不是"每次巡检的快照"
        severity = "info" if alert.get("skipped") else "critical"
        record = sink.emit(alert, severity=severity, dry_run=dry_run, group=group)
        records.append(record)
        if not record["suppressed"] and not dry_run:
            posts.append(post_webhook(record))
    return records, posts


# ---------------------------------------------------------------------------
# dry-run：构造假事件，验证 sink + 去重窗口
# ---------------------------------------------------------------------------


def fake_events() -> list[dict[str, Any]]:
    """七条红线的构造事件（形状与真实告警一致）。"""
    return [
        {"name": "duplicate_side_effects", "ok": False, "value": 1, "threshold": "== 0",
         "source": "obs",
         "evidence": {"duplicate_pairs": [
             {"trace_id": "tr-drill", "idempotency_key": "drill-key-1", "spans": ["s1", "s2"]}]}},
        {"name": "verify_chain", "ok": False, "value": 1, "threshold": "0 broken",
         "source": "obs",
         "evidence": {"failed_chains": ["control"],
                      "chains": [{"chain": "control", "ok": False, "first_broken_seq": 3}]}},
        {"name": "forward_stalls", "ok": False, "value": 1, "threshold": "== 0",
         "source": "obs",
         "evidence": {"stalls": [{"run": "drill-run", "reasons": ["timed_out"]}]}},
        {"name": "waiting_sustained", "ok": False, "value": 12.0, "threshold": "< 5 s",
         "source": "engine", "evidence": {"longest_streak_s": 12.0, "samples": 5}},
        {"name": "preemption_growth", "ok": False, "value": 7, "threshold": "<= 0",
         "source": "engine", "evidence": {"first": 0, "last": 7}},
        {"name": "kv_cache_saturation", "ok": False, "value": 0.93, "threshold": "<= 0.8",
         "source": "engine", "evidence": {"kv_peak": 0.93}},
        {"name": "ttft_p95", "ok": False, "value": 8100.0, "threshold": "<= 5000 ms",
         "source": "engine", "evidence": {"ttft_p95_peak_ms": 8100.0}},
    ]


def run_dry_run(*, sink_path: Path, dedup_window_s: float = 300.0,
                now: datetime | None = None) -> dict[str, Any]:
    """构造假事件 → 落盘 → 同窗口内重复 → 断言去重生效。"""
    moment = now or _now()
    if sink_path.is_file():
        sink_path.unlink()  # dry-run 每次从空 sink 开始，保证断言可复现
    sink = FileSink(sink_path, dedup_window_s=dedup_window_s, now=moment)
    events = fake_events()

    rows: list[dict[str, Any]] = []
    first, _ = dispatch(events, sink=sink, dry_run=True, group="dry-run")
    rows.append({"status": PASS if len(first) == len(events) else FAIL,
                 "name": "dry-run 首轮落盘条数",
                 "actual": len(first), "expected": len(events)})
    rows.append({"status": PASS if not any(r["suppressed"] for r in first) else FAIL,
                 "name": "dry-run 首轮全部未去重",
                 "actual": sum(1 for r in first if r["suppressed"]), "expected": 0})

    again, _ = dispatch(events, sink=sink, dry_run=True, group="dry-run")
    rows.append({"status": PASS if all(r["suppressed"] for r in again) else FAIL,
                 "name": "同窗口内重复全部被去重",
                 "actual": sum(1 for r in again if r["suppressed"]), "expected": len(events)})
    rows.append({"status": PASS if all(r["occurrences"] == 2 for r in again) else FAIL,
                 "name": "occurrences 累加到 2",
                 "actual": sorted({r["occurrences"] for r in again}), "expected": [2]})

    # 窗口外：把时钟推到 dedup_window 之后，同一个键必须重新触发
    later = moment + timedelta(seconds=dedup_window_s + 1)
    sink_later = FileSink(sink_path, dedup_window_s=dedup_window_s, now=later)
    after, _ = dispatch(events[:1], sink=sink_later, dry_run=True, group="dry-run")
    rows.append({"status": PASS if after and not after[0]["suppressed"] else FAIL,
                 "name": "窗口外重新触发（去重只压窗口内）",
                 "actual": [r["suppressed"] for r in after], "expected": [False]})
    rows.append({"status": PASS if after and after[0]["occurrences"] == 1 else FAIL,
                 "name": "窗口外 occurrences 重置为 1",
                 "actual": [r["occurrences"] for r in after], "expected": [1]})

    # 不同条件不能被误去重
    variant = dict(events[1])
    variant["evidence"] = {"failed_chains": ["review"]}
    sink_variant = FileSink(sink_path, dedup_window_s=dedup_window_s, now=moment)
    other, _ = dispatch([variant], sink=sink_variant, dry_run=True, group="dry-run")
    rows.append({"status": PASS if other and not other[0]["suppressed"] else FAIL,
                 "name": "不同条件（control vs review 断链）不被误去重",
                 "actual": [r["suppressed"] for r in other], "expected": [False]})

    # 落盘可解析 + 条数对得上
    lines = [ln for ln in sink_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    parsed: list[dict[str, Any]] = []
    bad = 0
    for line in lines:
        try:
            parsed.append(json.loads(line))
        except json.JSONDecodeError:
            bad += 1
    rows.append({"status": PASS if bad == 0 else FAIL, "name": "sink 全部是合法 JSON 行",
                 "actual": bad, "expected": 0})
    expected_lines = len(events) * 2 + len(after) + len(other)
    rows.append({"status": PASS if len(lines) == expected_lines else FAIL,
                 "name": "sink 行数 == 触发次数",
                 "actual": len(lines), "expected": expected_lines})
    rows.append({"status": PASS if all("fired_at" in r and "dedup_key" in r for r in parsed)
                 else FAIL, "name": "每条记录带 fired_at + dedup_key",
                 "actual": sum(1 for r in parsed if "fired_at" in r and "dedup_key" in r),
                 "expected": len(parsed)})
    unique_keys = len({r["dedup_key"] for r in parsed})
    # 七条红线各一个键 + 上面故意造的那个 variant（review 断链）= 8。
    # 若变体没能分开，这里会是 7 —— 那正说明去重键**太粗**（会把两件事压成一件）。
    rows.append({"status": PASS if unique_keys == len(events) + 1 else FAIL,
                 "name": "去重键数 == 七条 + 1 个变体（互不混淆）",
                 "actual": unique_keys, "expected": len(events) + 1})

    hooks = webhook_state()
    rows.append({"status": SKIP if not hooks["present"] else PASS,
                 "name": "webhook 通道",
                 "actual": f"env_present={hooks['present']} host_sha8={hooks['host_sha8']}",
                 "expected": "未配置则 SKIP（不写真实地址）"})

    failures = [r for r in rows if r["status"] == FAIL]
    return {
        "schema": 1,
        "mode": "dry-run",
        "tool": "ops/alerts_check.py",
        "checked_at": _iso(moment),
        "sink": str(sink_path).replace("\\", "/"),
        "dedup_window_s": dedup_window_s,
        "red_lines": list(OBS_LINES) + list(ENGINE_LINES),
        "synthetic_events": len(events),
        "records": len(lines),
        "occurrences": {r["name"]: r["occurrences"] for r in again},
        "webhook": hooks,
        "rows": rows,
        "ok": not failures,
        "failures": len(failures),
        "skips": sum(1 for r in rows if r["status"] == SKIP),
        "passes": sum(1 for r in rows if r["status"] == PASS),
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="P1-03 ③ 红线告警（obs 三条 + 引擎四条）")
    ap.add_argument("--db", default="", help="obs SQLite（不传则 obs 三条 SKIP）")
    ap.add_argument("--report", default="", help="obs/ingest-report.json")
    ap.add_argument("--run-dir", default="", help="run 目录（链兜底 + 前进停滞）")
    ap.add_argument("--control-audit", default="")
    ap.add_argument("--review-audit", default="")
    ap.add_argument("--engine-metrics", default="", help="引擎指标快照（JSONL 或 /metrics 文本）")
    ap.add_argument("--latency-meta", default="",
                    help="eval/latency 目录：把现场采到的 running/waiting 当引擎样本")
    ap.add_argument("--capacity", default=str(DEFAULT_CAPACITY), help="阈值来源")
    ap.add_argument("--sink", default="", help="sink 文件（默认 _wp11_ops/alerts/alerts-<date>.jsonl）")
    ap.add_argument("--dedup-window", type=float, default=300.0, help="去重窗口秒（默认 300）")
    ap.add_argument("--dry-run", action="store_true", help="构造假事件验证 sink/去重")
    ap.add_argument("--no-webhook", action="store_true", help="只落盘不外发")
    ap.add_argument("--out", default="")
    ap.add_argument("--md", default="")
    ap.add_argument("--json", dest="as_json", action="store_true")
    return ap


def _default_sink(suffix: str) -> Path:
    return DEFAULT_SINK_DIR / f"alerts-{_now().strftime('%Y%m%d')}{suffix}.jsonl"


def render_md(report: Mapping[str, Any]) -> str:
    verdict = "PASS" if report.get("ok") else "FAIL"
    lines = [
        "# 红线告警检查（P1-03 ③）",
        "",
        f"- **结论：{verdict}**　模式 `{report.get('mode')}`",
        f"- 时间：{report.get('checked_at')}　sink：`{report.get('sink')}`",
        f"- 去重窗口：{report.get('dedup_window_s')} s",
    ]
    if report.get("mode") == "dry-run":
        lines += [f"- 构造事件：{report.get('synthetic_events')} 条　落盘：{report.get('records')} 行",
                  f"- 第二轮 occurrences：{json.dumps(report.get('occurrences'), ensure_ascii=False)}"]
    lines += ["", "| 结论 | 检查项 | 实际 | 期望 |", "|---|---|---|---|"]
    for row in report.get("rows", []):
        lines.append(f"| {row['status']} | {row.get('name')} | {row.get('actual')} | "
                     f"{row.get('expected')} |")
    lines += [
        "",
        "## 七条红线",
        "",
        "- 可观测层（复用 `obs/alerts.py`，判据未改）：`duplicate_side_effects` / "
        "`verify_chain` / `forward_stalls`",
        "- 引擎层（本脚本）：`waiting_sustained`（`waiting>0` 持续）/ `preemption_growth` / "
        "`kv_cache_saturation`（>0.80）/ `ttft_p95`（>5 s）",
        "",
        "> 阈值唯一来源：`ops/capacity.yaml` 的 `alerts:` 段。webhook 只读环境变量 "
        "`OPS_ALERT_WEBHOOK`，代码与证据里没有真实地址/密钥。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    thresholds = load_thresholds(Path(args.capacity))

    if args.dry_run:
        sink = Path(args.sink) if args.sink else _default_sink("-dryrun")
        report = run_dry_run(sink_path=sink, dedup_window_s=args.dedup_window)
        report["thresholds"] = thresholds
    else:
        sink = Path(args.sink) if args.sink else _default_sink("")
        alerts, _rows = evaluate_all(
            db_path=args.db or None,
            report_path=args.report or None,
            run_dir=args.run_dir or None,
            engine_metrics=args.engine_metrics or None,
            thresholds=thresholds,
            control_audit=args.control_audit or None,
            review_audit=args.review_audit or None,
            latency_meta_dir=args.latency_meta or None,
        )
        file_sink = FileSink(sink, dedup_window_s=args.dedup_window)
        records, posts = dispatch(alerts, sink=file_sink,
                                  dry_run=args.no_webhook, group="scan")
        report = {
            "schema": 1, "mode": "scan", "tool": "ops/alerts_check.py",
            "checked_at": _iso(), "sink": str(sink).replace("\\", "/"),
            "dedup_window_s": args.dedup_window,
            "red_lines": list(OBS_LINES) + list(ENGINE_LINES),
            "alerts": [{k: a.get(k) for k in ("name", "ok", "value", "threshold")}
                       | {"skipped": bool(a.get("skipped"))} for a in alerts],
            "records": records, "webhook_posts": posts, "webhook": webhook_state(),
            "thresholds": thresholds,
            "ok": not any(not a.get("ok") and not a.get("skipped") for a in alerts),
            "rows": _rows,
            "failures": sum(1 for r in _rows if r["status"] == FAIL),
            "skips": sum(1 for r in _rows if r["status"] == SKIP),
            "passes": sum(1 for r in _rows if r["status"] == PASS),
        }

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                       encoding="utf-8", newline="\n")
    if args.md:
        out = Path(args.md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_md(report), encoding="utf-8", newline="\n")
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if report["ok"] else 1

    print(f"# alerts_check mode={report['mode']}  sink={report['sink']}")
    for row in report["rows"]:
        print(f"{row['status']:4s}  {str(row.get('name'))[:44]:44s}  "
              f"actual={str(row.get('actual'))[:26]:<26} expected={str(row.get('expected'))[:30]}")
    print("")
    print(f"# 结论：{'PASS' if report['ok'] else 'FAIL'}"
          f"（PASS {report['passes']} / FAIL {report['failures']} / SKIP {report['skips']}）")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

