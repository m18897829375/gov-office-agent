"""C4 最小 UI 服务（端口 3082）。

- 运行时目录默认 `runs/web-v1`（review.db / artifacts / review_audit.jsonl / trajectory.jsonl）；
- 生成器使用 C3 的 `FixtureGenerator`（`mock=true`），C5 会注入真引擎生成器；
- 静态页从 `web/` 提供；API 仍是 `create_app()` 的既有 + 场景端点；
- 不启 DSH、不调用模型；C5 真引擎需要 6017 `/health` 200；
- **D5 追加**：给 `--obs-db` 时挂载 `obs/api.py` 的 `/obs/**` 只读 router，并把 `/timeline`
  指到 `web/timeline.html`；不给 `--obs-db` 时行为与之前逐字段一致（不新增任何路由）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from api.app import create_app  # noqa: E402
from api.scenarios import ScenarioOptions  # noqa: E402
from gov_harness.cli import build_runtime  # noqa: E402
from gov_harness.models import SystemClock  # noqa: E402
from obs.api import make_router  # noqa: E402
from scenarios.artifacts import SCENARIO_POLICY  # noqa: E402
from scenarios.engine import OpenAICompatibleEngine  # noqa: E402
from scenarios.generator import FixtureGenerator  # noqa: E402
from scenarios.real_generator import RealGenerator  # noqa: E402

WEB_DIR = ROOT / "web"

DEV_KEYS: dict[str, dict] = {
    "clerk-key": {
        "user_id": "clerk-01",
        "tenant_id": "t1",
        "roles": ["clerk"],
        "clearance": "public",
    },
    "reviewer-key": {
        "user_id": "reviewer-01",
        "tenant_id": "t1",
        "roles": ["reviewer"],
        "clearance": "internal",
    },
    "admin-key": {
        "user_id": "admin-01",
        "tenant_id": "t1",
        "roles": ["admin"],
        "clearance": "sensitive",
    },
}


def load_keys() -> dict[str, dict]:
    raw = os.environ.get("GOV_API_KEYS")
    if raw:
        return json.loads(raw)
    return {key: dict(value) for key, value in DEV_KEYS.items()}


def engine_health(url: str = "http://127.0.0.1:6017/health", timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(resp.status) == 200
    except Exception:  # noqa: BLE001 - 探针失败不影响 C4 夹具演示
        return False


def auth_mode() -> str:
    """当前身份模式；缺省 static（与 api.app 保持一致）。"""
    return (os.environ.get("GOV_AUTH_MODE") or "static").strip().lower()


def print_startup_identity(app, host: str, port: int, stream=None) -> str | None:
    """把 Web 启动期的身份提示打到 **stdout**（P1-02 ③）。

    - `static`：打印开发 key 提示（仅本地演示）；
    - `oidc`：打印**一次性登录 URL**（含 state/nonce，但不含任何密钥/令牌），
      供操作员在浏览器打开；**绝不写日志、报告或 run_root 文件**。

    返回打印出的登录 URL（非 oidc 模式返回 None）。
    """
    out = stream if stream is not None else sys.stdout
    provider = getattr(getattr(app, "state", None), "gov", None)
    provider = getattr(provider, "auth_provider", None)
    if provider is not None and getattr(provider, "name", "") == "oidc":
        login = provider.authorization_url(
            redirect_uri=f"http://{host}:{port}/sso/callback"
        )
        print(
            "[web] SSO 登录（仅本次 stdout，不落日志/报告；回调 /sso/callback 需 OA 注册）:",
            file=out,
        )
        print(f"[web] {login.url}", file=out)
        return login.url
    print("[web] keys       : clerk-key / reviewer-key / admin-key（仅开发演示）", file=out)
    return None


def build_app(
    port: int = 3082,
    engine_kind: str = "fixture",
    obs_db: str | Path | None = None,
    obs_run_dir: str | Path | None = None,
    obs_report: str | Path | None = None,
):
    run_root = Path(
        os.environ.get("GOV_SCENARIO_RUN_ROOT") or (ROOT / "runs" / "web-v1")
    )
    run_root.mkdir(parents=True, exist_ok=True)
    rt = build_runtime(run_root, clock=SystemClock(), policy_path=SCENARIO_POLICY)
    if engine_kind == "real":
        engine = OpenAICompatibleEngine(
            base_url=os.environ.get("GOV_ENGINE_BASE_URL", "http://127.0.0.1:6017"),
            model=os.environ.get("GOV_ENGINE_MODEL", "moe-a3b"),
            requests_path=run_root / "requests.jsonl",
        )
        generator = RealGenerator(engine=engine, clock=rt.clock)
    else:
        generator = FixtureGenerator()
    app = create_app(
        rt,
        api_keys=load_keys(),
        openapi_out=None,
        scenario_options=ScenarioOptions(generator=generator),
    )
    if obs_db:
        # 只读观测 router：库不存在时 make_router 直接抛错（启动即失败，不静默 200 空树）
        app.include_router(
            make_router(
                obs_db,
                run_dir=obs_run_dir or None,
                report_path=obs_report or None,
            )
        )
        timeline_page = WEB_DIR / "timeline.html"
        if timeline_page.is_file():

            @app.get("/timeline", include_in_schema=False)
            def timeline() -> FileResponse:  # noqa: D401 - 静态页
                return FileResponse(timeline_page)

    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
    return app, rt, run_root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="C4/C5 最小 UI 服务")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3082)
    parser.add_argument(
        "--engine",
        choices=["fixture", "real"],
        default="fixture",
        help="fixture=C3/C4 夹具演示；real=真引擎（需 6017 /health 200）",
    )
    parser.add_argument(
        "--obs-db",
        default="",
        help="观测库路径（例如 obs/obs.db）；给了才挂 /obs/** 与 /timeline",
    )
    parser.add_argument(
        "--obs-run-dir",
        default="",
        help="run 目录（/obs/alerts 的链兜底与 DSH run 级前向停滞；默认空=SKIP）",
    )
    parser.add_argument(
        "--obs-report",
        default="",
        help="obs/ingest-report.json（/obs/alerts 从中取 chains）",
    )
    args = parser.parse_args(argv)
    if not WEB_DIR.is_dir():
        print(f"[web] web dir not found: {WEB_DIR}", file=sys.stderr)
        return 2
    obs_db = Path(args.obs_db) if args.obs_db else None
    obs_run_dir = Path(args.obs_run_dir) if args.obs_run_dir else None
    obs_report = Path(args.obs_report) if args.obs_report else None
    if obs_db is not None and not obs_db.is_file():
        print(f"[web] --obs-db not found: {obs_db}", file=sys.stderr)
        return 2
    health = engine_health()
    if args.engine == "real" and not health:
        print(
            "[web] --engine real but 6017 /health is not 200; "
            "refusing to pretend real. Start the engine or use --engine fixture.",
            file=sys.stderr,
        )
        return 2
    app, rt, run_root = build_app(
        port=args.port,
        engine_kind=args.engine,
        obs_db=obs_db,
        obs_run_dir=obs_run_dir,
        obs_report=obs_report,
    )
    print("=" * 72)
    print("[web] 政务业务闭环 C1–C6 最小 UI")
    print(f"[web] URL        : http://{args.host}:{args.port}")
    print(f"[web] run_root   : {run_root}")
    print(f"[web] audit      : {run_root / 'audit.jsonl'}")
    print(f"[web] review     : {run_root / 'review_audit.jsonl'}")
    print(f"[web] generator  : {args.engine} (mock={args.engine != 'real'})")
    print(f"[web] engine 6017: {'OK' if health else 'unreachable（夹具演示不依赖它）'}")
    print_startup_identity(app, args.host, args.port)
    if obs_db is not None:
        print(f"[web] obs db     : {obs_db}")
        print(f"[web] obs run dir: {obs_run_dir if obs_run_dir is not None else '（未给：forward_stalls 记 SKIP）'}")
        print(f"[web] obs report : {obs_report if obs_report is not None else '（未给）'}")
        print(f"[web] timeline   : http://{args.host}:{args.port}/timeline")
    print("=" * 72)
    import uvicorn  # 延迟导入，避免 --help 也加载

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
