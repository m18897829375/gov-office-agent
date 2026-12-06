"""C4 最小 UI 服务（端口 3082）。

- 运行时目录默认 `runs/web-v1`（review.db / artifacts / review_audit.jsonl / trajectory.jsonl）；
- 生成器（`--engine`，**默认 `dsh`**）：
  - `dsh`（**产品默认**，WP13-B1）：**真实 DSH headless 会话**（`DSHGenerator`，模型自己在
    会话里调业务 MCP 工具落稿）。先 bind 真实 socket（`serve_uvicorn`）拿到 base_url，再用
    该 URL 构造生成器（MCP 业务服务器是独立进程，必须走真端口）；服务主线程阻塞等待 Ctrl+C。
  - `fixture`（**仅测试/CI**）：C3 `FixtureGenerator`（`mock=true`），只用于 UI/契约演示；
  - `real`（**dev-only**）：C5 `RealGenerator` + 6017 OpenAI 兼容引擎（需 6017 `/health` 200），
    必须显式给 `--dev-real`（或 `GOV_DEV_REAL=1`）才允许，属对照实验，**不是产品路径**；
- 静态页从 `web/` 提供；API 仍是 `create_app()` 的既有 + 场景端点；
- 不启 DSH 的场景下不调用模型；
- **D5 追加**：给 `--obs-db` 时挂载 `obs/api.py` 的 `/obs/**` 只读 router，并把 `/timeline`
  指到 `web/timeline.html`；不给 `--obs-db` 时行为与之前逐字段一致（不新增任何路由）。
- **WP12 追加**（纯新增，`fixture` / `real` 的既有行为不变）：
  - `GET /v1/scenarios/dsh-sessions`：只读扫描 `<run_root>/dsh/*/meta.json`，给 UI 展示
    「这个任务由哪次真实 DSH 会话生成」的证据（空目录返回 `{"items":[],"total":0}`，不 500）；
  - 该端点 `include_in_schema=False`：不改 `api/openapi.json` 的 path 计数契约。
- **WP13-B1 追加**：`--engine` 默认 `dsh`、`real` 降级 dev-only、任务详情/`/tasks/{id}/sessions`
  带 DSH 会话绑定；扫描函数迁到 `api.scenarios.scan_dsh_sessions`（本模块继续导出同名函数）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from fastapi import Request  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from api.app import create_app  # noqa: E402
from api.auth import authenticate  # noqa: E402
from api.scenarios import (  # noqa: E402
    DSH_RUN_SUBDIR,  # noqa: F401 - 兼容旧引用（原模块常量，现由 api.scenarios 提供）
    ScenarioOptions,
    dsh_evidence_root,
    scan_dsh_sessions,
)
from gov_harness.cli import build_runtime  # noqa: E402
from gov_harness.models import SystemClock  # noqa: E402
from obs.api import make_router  # noqa: E402
from scenarios.artifacts import SCENARIO_POLICY  # noqa: E402
from scenarios.dsh_generator import DSHGeneratorSlot  # noqa: E402
from scenarios.engine import OpenAICompatibleEngine  # noqa: E402
from scenarios.generator import FixtureGenerator, GenerationError  # noqa: E402
from scenarios.real_generator import RealGenerator  # noqa: E402

WEB_DIR = ROOT / "web"
DEFAULT_ENGINE = "dsh"
ENGINE_CHOICES = ("dsh", "fixture", "real")
#: WP13-B1：路径从环境变量或仓库相对路径派生（不写死宿主绝对路径）。
#: 用 `GOV_DSH_*` 前缀：裸 `DSH_HOME`/`DSH_PROFILE` 属于**宿主 DSH 运行时**自己，
#: 沿用同名会把宿主 home（`~/.dsh`）误当业务 home。
DEFAULT_DSH_HOME = Path(
    os.environ.get("GOV_DSH_HOME") or (ROOT / "dsh" / "dsh-home")
)
#: profile **名**只认 `GOV_DSH_PROFILE_NAME`（默认 `biz`）。
#: 刻意**不读** `GOV_DSH_PROFILE`：那是供应链闸门的 **patch 文件路径**
#: （`deploy/serve_api.py` 与 `supply.startup_guard` 的既有语义，WP13-B2b2 拆名）。
#: 若把路径当 profile 名，DSH 会报 `profile ... does not exist`。
DEFAULT_DSH_PROFILE = str(os.environ.get("GOV_DSH_PROFILE_NAME") or "biz")
DEFAULT_DSH_TIMEOUT_S = 300.0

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


def flash_relay_health() -> bool:
    """Check the configured, loopback-only Flash relay without a model request."""
    port = int(os.environ["FLASH_RELAY_PORT"])
    url = f"http://127.0.0.1:{port}/route-check"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + os.environ["FLASH_RELAY_TOKEN"]})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=2) as response:
            route = json.load(response)
        return route == {"model": "deepseek-flash", "upstream": "https://api.deepseek.com/v1/chat/completions",
                         "probe": "local-relay"}
    except (OSError, ValueError):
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


# ---------------------------------------------------------------------------
# WP12：DSH 会话证据（只读）
# ---------------------------------------------------------------------------
# 扫描实现已迁到 `api.scenarios.scan_dsh_sessions` / `dsh_evidence_root`（单一来源，
# 任务详情与 `/tasks/{id}/sessions` 端点复用同一份口径）。本模块继续以同名函数导出，
# 兼容既有调用与 `tests/test_web_dsh.py` 的导入路径。


def attach_dsh_sessions_api(app, run_root: str | Path) -> None:
    """挂 `GET /v1/scenarios/dsh-sessions`（只读；认证口径同 `/v1/scenarios/tasks`）。

    - 认证：`api.auth.authenticate`（static key / hmac / oidc 全走同一套）；
      任何已认证主体可读（与 `/v1/scenarios/tasks` 一致：clerk / reviewer / admin 都可）；
    - 未认证 → 既有统一错误体 401（复用 `create_app` 的 `ApiError` handler）；
    - `include_in_schema=False`：不写进 openapi，避免改动既有 path 计数契约。
    """

    @app.get("/v1/scenarios/dsh-sessions", include_in_schema=False)
    def list_dsh_sessions(request: Request) -> dict[str, Any]:  # noqa: D401 - 只读端点
        state = app.state.gov
        principal = authenticate(
            authorization=request.headers.get("Authorization"),
            dev_subject_header=request.headers.get("X-Subject-JSON"),
            keys=state.keys,
            dev_subject=state.dev_subject,
            provider=state.auth_provider,
        )
        request.state.auth_mode = principal.auth_method
        items = scan_dsh_sessions(run_root)
        return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# WP12：DSH 生成器（懒构造；先 bind 端口，再拿 base_url 造）
# ---------------------------------------------------------------------------
class DSHGeneratorProxy(DSHGeneratorSlot):
    """dsh 模式的生成器代理：真 `DSHGenerator` 由 `_serve_dsh` 在 bind 之后构造。

    为什么用代理而不是直接 `ScenarioOptions(generator=...)`：
    - `build_app(engine_kind="dsh")` 必须**不启动 DSH**（测试口径），而 MCP 业务服务器
      是独立进程、必须回调真实端口 —— 端口只有在 `serve_uvicorn` bind 之后才知道；
    - `ScenarioApp` 会缓存第一次装配出来的生成器，所以这里缓存的是**代理**，
      它每次调用才去 holder 里取当前的真生成器（不会把"未就绪"状态缓存死）。

    失败口径（**不回退 fixture**）：
    - `generate()` / `samples()`：未就绪 → 等 `ready_event`（最多 `ready_wait_s` 秒），
      仍未就绪 → `GenerationError` → API `502 upstream_unavailable`；
    - `describe()`：未就绪时返回 `ready=false` 的诚实描述（不阻塞页面）。
    """

    kind = "dsh"

    def _generator(self) -> Any:
        generator = self._holder.get("generator")
        if generator is None:
            event = self._holder.get("ready_event")
            wait_s = float(self._holder.get("ready_wait_s", 120.0))
            if event is not None and wait_s > 0:
                event.wait(wait_s)
            generator = self._holder.get("generator")
        if generator is None:
            raise GenerationError(
                "dsh engine is not ready: DSHGenerator has not been constructed yet. "
                "dsh 模式必须先 bind 端口、构造生成器后才会接生成请求；"
                "直接 build_app(engine_kind='dsh') 只建 app（测试口径），不启动 DSH。"
            )
        return generator

    def generate(self, **kwargs: Any) -> Any:
        return self._generator().generate(**kwargs)

    def samples(self, scenario_key: str) -> dict[str, Any]:
        return self._generator().samples(scenario_key)

    def describe(self) -> dict[str, Any]:
        generator = self._holder.get("generator")
        if generator is None:
            return {
                "kind": "dsh",
                "model": "dsh/deepseek-flash",
                "backend": "DeepSeek API",
                "startup_probe": "local relay route only",
                "mock": False,
                "ready": False,
                "profile": self._holder.get("profile") or DEFAULT_DSH_PROFILE,
                "note": (
                    "DSHGenerator 尚未构造（服务 bind 之后才构造）；"
                    "此时任何生成请求都会显式 502，不会回退 fixture。"
                ),
            }
        described = dict(generator.describe())
        described["ready"] = True
        return described


def dsh_generator_from_holder(holder: dict[str, Any]) -> Any:
    """`ScenarioOptions.generator_factory` 的取值器（服务侧懒取）：返回代理，不构造 DSH。"""
    return DSHGeneratorProxy(holder)


def build_dsh_generator(
    *,
    base_url: str,
    run_root: str | Path,
    python_exe: str | Path | None = None,
    dsh_home: str | Path | None = None,
    dsh_profile: str = DEFAULT_DSH_PROFILE,
    dsh_timeout: float = DEFAULT_DSH_TIMEOUT_S,
    session_tag: str = "",
) -> tuple[Any, Any]:
    """用**已 bind 的真实 base_url** 构造 `(DSHGenerator, httpx.Client)`。

    - `run_dir=<run_root>`：`dsh/run_task.run()` 会把证据写到 `<run_root>/dsh/<label>/`
      （prompt.txt / events.jsonl / stderr.log / meta.json / session.v4.jsonl），
      正好是 `/v1/scenarios/dsh-sessions` 扫描的位置；
    - `api_base=base_url`：MCP 业务服务器（独立进程）通过它回调本服务；
    - 不 fallback：`DSHGenerator` 失败一律 `GenerationError` → API 502。
    """
    import httpx

    from scenarios.dsh_generator import DSHGenerator

    home = Path(dsh_home or DEFAULT_DSH_HOME)
    profile = str(dsh_profile or DEFAULT_DSH_PROFILE)
    if not (home / "profiles" / profile / "cordis.patch.yml").is_file():
        raise ValueError(
            f"DSH profile missing: {home / 'profiles' / profile}. "
            "Run `python dsh/setup_home.py` first."
        )
    timeout_s = float(dsh_timeout)
    client = httpx.Client(
        base_url=base_url,
        timeout=max(600.0, timeout_s + 60.0),
    )
    generator = DSHGenerator(
        client,
        run_dir=Path(run_root),
        api_base=base_url,
        python_exe=str(python_exe or sys.executable),
        profile=profile,
        dsh_home=home,
        timeout_s=timeout_s,
        session_tag=session_tag,
    )
    return generator, client


def build_app(
    port: int = 3082,
    engine_kind: str = DEFAULT_ENGINE,
    obs_db: str | Path | None = None,
    obs_run_dir: str | Path | None = None,
    obs_report: str | Path | None = None,
    dsh_holder: dict[str, Any] | None = None,
):
    """建 app（不启端口、不起 DSH）。

    `engine_kind` 默认 `dsh`（产品默认）；**测试必须显式传 `"fixture"`**，否则会静默
    落到 dsh 路径（`build_app(engine_kind="dsh")` 本身不启动 DSH，只在生成时显式 502）。

    `dsh_holder`：dsh 模式的生成器槽位。`build_app` 只把
    `ScenarioOptions(generator_factory=...)` 装进去，**不构造 `DSHGenerator`**；
    真正的构造在 `_serve_dsh`（bind 到真实端口之后）由 `build_dsh_generator` 完成。
    """
    run_root = Path(
        os.environ.get("GOV_SCENARIO_RUN_ROOT") or (ROOT / "runs" / "web-v1")
    )
    run_root.mkdir(parents=True, exist_ok=True)
    rt = build_runtime(run_root, clock=SystemClock(), policy_path=SCENARIO_POLICY)
    # WP13-B1：任务详情/`/tasks/{id}/sessions` 的 DSH 会话证据根目录
    # 与 `dsh/run_task.run(run_dir=run_root)` 的落盘位置同源。
    dsh_root: Path | None = run_root
    if engine_kind == "dsh":
        # 生成器在**服务 bind 之后**才构造（MCP 业务服务器是独立进程，必须走真端口）。
        # 这里只给工厂：`build_app(engine_kind="dsh")` 本身**不启动 DSH**（测试口径）。
        holder = dsh_holder if dsh_holder is not None else {}
        scenario_options = ScenarioOptions(
            generator_factory=lambda _rt: dsh_generator_from_holder(holder),
            dsh_evidence_root=dsh_root,
        )
    elif engine_kind == "real":
        engine = OpenAICompatibleEngine(
            base_url=os.environ.get("GOV_ENGINE_BASE_URL", "http://127.0.0.1:6017"),
            model=os.environ.get("GOV_ENGINE_MODEL", "moe-a3b"),
            requests_path=run_root / "requests.jsonl",
        )
        generator = RealGenerator(engine=engine, clock=rt.clock)
        scenario_options = ScenarioOptions(
            generator=generator, dsh_evidence_root=dsh_root
        )
    else:
        generator = FixtureGenerator()
        scenario_options = ScenarioOptions(
            generator=generator, dsh_evidence_root=dsh_root
        )
    router = None
    if engine_kind == "dsh":
        from api.routing import FailoverRouter, ModelEntry
        router = FailoverRouter([ModelEntry(
            id="deepseek-flash", provider="openai-completions", clearance_max="public",
            context_window=65536, max_tokens=8192, timeout_ms=180000, health="unknown",
        )])
    app = create_app(
        rt,
        router=router,
        api_keys=load_keys(),
        openapi_out=None,
        scenario_options=scenario_options,
    )
    # WP12：只读 DSH 会话证据（三种 engine 都挂；无会话时返回空列表，页面不出现 DSH 字样）
    attach_dsh_sessions_api(app, run_root)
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


def _print_banner(run_root: Path, args, health: bool) -> None:
    print("=" * 72)
    print("[web] 政务业务闭环 C1–C6 最小 UI")
    print(f"[web] URL        : http://{args.host}:{args.port}")
    print(f"[web] run_root   : {run_root}")
    print(f"[web] audit      : {run_root / 'audit.jsonl'}")
    print(f"[web] review     : {run_root / 'review_audit.jsonl'}")
    if args.engine == "dsh":
        print("[web] generator  : dsh（**产品默认**；mock=False；真实 DSH headless 会话 + 业务 MCP）")
    elif args.engine == "real":
        print(
            "[web] generator  : real（**dev-only 对照实验**，非产品路径；"
            f"mock=False）"
        )
    else:
        print("[web] generator  : fixture（**仅测试/CI**；mock=True；不得作为产品证据）")
    if args.engine == "dsh":
        print("[web] DeepSeek Flash relay: local route ready; upstream inference verified per response.")
        return
    print(f"[web] engine 6017: {'OK' if health else 'unreachable（fixture 演示不依赖它）'}")


def _serve_dsh(app, rt, run_root: Path, args, holder: dict[str, Any]) -> int:
    """dsh 模式的常驻服务：后台线程 uvicorn + 主线程阻塞等待（Ctrl+C 退出）。"""
    import threading

    from scenarios.e2e.run_e2e import serve_uvicorn

    holder.setdefault("profile", args.dsh_profile)
    holder.setdefault("ready_wait_s", 120.0)
    ready = threading.Event()
    holder["ready_event"] = ready
    try:
        with serve_uvicorn(app, host=args.host, port=args.port, log_level="info") as base_url:
            try:
                generator, client = build_dsh_generator(
                    base_url=base_url,
                    run_root=run_root,
                    python_exe=sys.executable,
                    dsh_home=args.dsh_home,
                    dsh_profile=args.dsh_profile,
                    dsh_timeout=args.dsh_timeout,
                    session_tag=f"gui-{datetime.now().strftime('%Y%m%dT%H%M%S')}",
                )
            except ValueError as exc:
                print(f"[web] {exc}", file=sys.stderr)
                return 2
            holder["generator"] = generator
            holder["client"] = client
            ready.set()
            port = urlsplit(base_url).port or args.port
            print(f"[web] URL        : {base_url}")
            print(f"[web] 页面       : {base_url}/#key=clerk-key（仅本地开发 key 提示，不打印密钥明文）")
            print(f"[web] dsh home   : {generator.dsh_home}")
            print(f"[web] dsh profile: {generator.profile}")
            print(f"[web] dsh timeout: {args.dsh_timeout:g}s")
            print(f"[web] dsh 证据   : {dsh_evidence_root(run_root)}/*/meta.json")
            print("[web] dsh 证据 API: GET /v1/scenarios/dsh-sessions（需 Bearer key）")
            print_startup_identity(app, args.host, port)
            print("[web] 就绪：Ctrl+C 退出", flush=True)
            try:
                while True:
                    time.sleep(1.0)
            except KeyboardInterrupt:
                print("[web] 收到 Ctrl+C，正在停止服务…", file=sys.stderr)
            finally:
                try:
                    client.close()
                except Exception:  # noqa: BLE001 - 退出路径不再抛
                    pass
    except RuntimeError as exc:
        print(f"[web] 启动失败（{args.host}:{args.port}）：{exc}", file=sys.stderr)
        return 2
    finally:
        rt.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="C4/C5 最小 UI 服务（含真实 DSH 会话）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=3082)
    parser.add_argument(
        "--engine",
        choices=list(ENGINE_CHOICES),
        default=DEFAULT_ENGINE,
        help=(
            "dsh=真实 DSH headless 会话（本 Flash 实验需本机转发路由就绪）；"
            "fixture=夹具，仅测试/CI；real=6017 直连，dev-only（需 --dev-real）"
        ),
    )
    parser.add_argument(
        "--dev-real",
        action="store_true",
        help="显式允许 --engine real（dev-only 对照实验；也可用环境变量 GOV_DEV_REAL=1）",
    )
    parser.add_argument(
        "--dsh-home",
        default=str(DEFAULT_DSH_HOME),
        help=f"DSH home（默认 {DEFAULT_DSH_HOME}）；仅 --engine dsh 使用",
    )
    parser.add_argument(
        "--dsh-profile",
        default=DEFAULT_DSH_PROFILE,
        help="DSH profile（默认 biz：只挂 6 个业务 MCP 工具 + L1/L2 插件）",
    )
    parser.add_argument(
        "--dsh-timeout",
        type=float,
        default=DEFAULT_DSH_TIMEOUT_S,
        help="单次 DSH 会话超时秒数（默认 300）",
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
    health = flash_relay_health() if args.engine == "dsh" else engine_health()
    dev_real = bool(args.dev_real or str(os.environ.get("GOV_DEV_REAL") or "").strip() in ("1", "true", "True"))
    if args.engine == "real" and not dev_real:
        print(
            "[web] --engine real 是 dev-only 对照实验，不是产品路径；"
            "它绕过 DSH 会话、没有会话级证据，不得用于任何用户可见任务。"
            "确需对照请显式加 --dev-real（或设 GOV_DEV_REAL=1）；"
            "产品路径请用默认的 --engine dsh。",
            file=sys.stderr,
        )
        return 2
    if args.engine == "dsh" and not health:
        print("[web] Flash loopback relay route is unavailable; refusing to start DSH.", file=sys.stderr)
        return 2
    if args.engine == "real" and not health:
        print(
            f"[web] --engine {args.engine} but 6017 /health is not 200; "
            "refusing to pretend the model is up. Start the 6017 engine, or "
            "run `--engine fixture` explicitly for offline UI/tests only.",
            file=sys.stderr,
        )
        return 2
    if args.engine == "dsh":
        profile_dir = Path(args.dsh_home) / "profiles" / args.dsh_profile
        if not (profile_dir / "cordis.patch.yml").is_file():
            print(
                f"[web] DSH profile missing: {profile_dir} (file cordis.patch.yml). "
                "Run `python dsh/setup_home.py` first; refusing to start dsh without a profile.",
                file=sys.stderr,
            )
            return 2
    holder: dict[str, Any] = {}
    app, rt, run_root = build_app(
        port=args.port,
        engine_kind=args.engine,
        obs_db=obs_db,
        obs_run_dir=obs_run_dir,
        obs_report=obs_report,
        dsh_holder=holder,
    )
    _print_banner(run_root, args, health)
    if obs_db is not None:
        print(f"[web] obs db     : {obs_db}")
        print(f"[web] obs run dir: {obs_run_dir if obs_run_dir is not None else '（未给：forward_stalls 记 SKIP）'}")
        print(f"[web] obs report : {obs_report if obs_report is not None else '（未给）'}")
        print(f"[web] timeline   : http://{args.host}:{args.port}/timeline")
    if args.engine == "dsh":
        print("=" * 72)
        return _serve_dsh(app, rt, run_root, args, holder)
    print_startup_identity(app, args.host, args.port)
    print("=" * 72)
    import uvicorn  # 延迟导入，避免 --help 也加载

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
