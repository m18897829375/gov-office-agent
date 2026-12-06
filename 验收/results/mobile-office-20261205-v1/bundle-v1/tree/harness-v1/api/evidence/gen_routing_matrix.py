#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 `api/evidence/routing-matrix.md`（M6-c 路由矩阵，实跑非示意）。

用法（仓库根）：
    python harness-v1/api/evidence/gen_routing_matrix.py

原则：
- 不碰 6017、不启端口：failover 用闭包桩，API 面用 TestClient；
- 生产代码零改动；只写这一份证据文件。
"""

from __future__ import annotations

import io
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))  # harness-v1/
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from api.errors import ApiError  # noqa: E402
from api.routing import (  # noqa: E402
    CircuitBreaker,
    FailoverRouter,
    ModelEntry,
    UpstreamError,
)


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def main() -> int:
    out = io.StringIO()

    def w(line: str = "") -> None:
        out.write(line + "\n")
        print(line)

    w("# M6-c 路由矩阵（实跑，非示意）")
    w()
    w("生成方式：`python api/evidence/gen_routing_matrix.py`（生产代码零改动，全部用闭包桩）。")
    w()

    default = FailoverRouter.from_path(os.path.join(ROOT, "api", "models.yaml"))
    fcfg = FailoverRouter.from_path(os.path.join(ROOT, "api", "models.failover.yaml"))
    w("## 1. 注册表")
    w()
    w(f"- 默认配置启用模型：{[e.id for e in default.available()]}（备 `moe-a3b-backup` enabled=false）")
    w(f"- 演练配置启用模型：{[e.id for e in fcfg.available()]}")
    w(f"- 默认配置指纹：`{default.config_fingerprint[:23]}…`")
    w()
    w("## 2. 候选过滤（密级 fail-closed）")
    w()
    for clr in ("public", "internal", "sensitive", "secret"):
        ids = [e.id for e in fcfg.eligible(clr)]
        w(f"- 主体密级 `{clr}` → 候选 {ids}")
    for label, fn in (
        ("显式请求备模型 + secret", lambda: fcfg.eligible("secret", requested_model="moe-a3b-backup")),
        ("显式请求已禁用模型", lambda: default.eligible("internal", requested_model="moe-a3b-backup")),
        ("显式请求未知模型", lambda: fcfg.eligible("internal", requested_model="nope")),
    ):
        try:
            fn()
        except ApiError as exc:
            w(f"- {label} → `{exc.status} {exc.code}`")
    w()

    w("## 3. 切换与熔断")
    w()
    clk = Clock()
    router = FailoverRouter(
        [
            ModelEntry(id="main", clearance_max="secret"),
            ModelEntry(id="backup", clearance_max="internal"),
        ],
        breaker=CircuitBreaker(threshold=2, cooldown_s=30, clock=clk),
    )

    def make(fail: dict[str, str]):
        def call(entry: ModelEntry) -> str:
            if entry.id in fail:
                raise UpstreamError(fail[entry.id])
            return f"ok:{entry.id}"

        return call

    r = router.run(make({"main": "connection"}), "internal")
    w(f"- 主模型 connection 失败 → served_by=`{r.served_by}`、attempts={[a.to_dict() for a in r.attempts]}")
    try:
        router.run(make({"main": "client_error"}), "internal")
    except ApiError as exc:
        w(
            f"- 主模型 4xx → `{exc.code}`、failover={exc.details['failover']}、"
            f"尝试={[a['model'] for a in exc.details['attempts']]}"
        )
    for _ in range(2):
        router.run(make({"main": "server_error"}), "internal")
    w(f"- 连续 2 次 5xx 后 main 熔断状态：`{router.breaker_state()['main']['state']}`")
    r = router.run(make({}), "internal")
    w(f"- open 期间 → served_by=`{r.served_by}`、attempts={[a.to_dict() for a in r.attempts]}")
    clk.now += 31
    r = router.run(make({}), "internal")
    w(f"- 冷却 31s 后 half-open 探测 → served_by=`{r.served_by}`、main 状态=`{router.breaker_state()['main']['state']}`")
    w()

    w("## 4. API 面（TestClient，未启端口）")
    from api_helpers import make_client  # noqa: PLC0415

    from gov_harness.cli import build_runtime  # noqa: PLC0415

    rt = build_runtime(tempfile.mkdtemp(prefix="routing-matrix-"))
    try:
        client = make_client(rt)
        hz = client.get("/v1/healthz").json()
        w(f"- `/v1/healthz`.router = `{hz['router']}`")
        ms = client.get("/v1/models", headers={"Authorization": "Bearer clerk-key"}).json()
        pairs = [(m["id"], m["tier"], m["breaker"]["state"]) for m in ms["models"]]
        w(f"- `/v1/models` → active=`{ms['active']}`、models={pairs}")
        resp = client.post(
            "/v1/tasks",
            json={"scenario": "policy_qa"},
            headers={"Authorization": "Bearer clerk-key", "Idempotency-Key": "matrix-1"},
        )
        body = resp.json()
        w(
            f"- `POST /v1/tasks` → {resp.status_code}、model=`{body['model']}`、"
            f"fingerprints.models_config=`{body['fingerprints']['models_config'][:23]}…`"
        )
    finally:
        rt.close()
    w()
    w("## 5. 未验证 / 已知边界")
    w()
    w("- 没有第二台真实 vLLM：备模型的**端到端**切换未在真实端点上验证（切换语义由闭包桩覆盖）；")
    w("- `timeout_ms` 目前只进注册表与响应，API 不直接调用模型，超时由 DSH/客户端承担；")
    w("- 成本归因（`cost_per_1k_*`）字段保留但未参与路由（N 子系统落地后再接）。")

    path = os.path.join(HERE, "routing-matrix.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(out.getvalue())
    print(f"written: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
