#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装后自检（在装好的 venv 里运行，离线）。

    <target>/venv/bin/python deploy/verify_install.py --target <target>

检查项（每项 pass/fail 写 verify-report.json）：
  1. imports        —— gov_harness / api / context / eval / obs / training 可导入
  2. policy_compile —— policy/compile_json.py --check 与 compile_rego.py --check
  3. gate_regress   —— eval/gate.py --suite regression（当前回归集全部通过，条数动态解析）
  4. pytest         —— harness-v1/tests 全量（无 GPU 依赖；node 跨界测试由 -k 排除）
  5. versions       —— 关键包版本与策略指纹
  6. authz          —— 身份适配器签发 + 校验往返
  7. dsh_files      —— WP13-B2b2：dsh/ 与 mcp/ 的接线文件真的在包里
  8. dsh_home       —— dsh/setup_home.py --check → ok=True（home 已部署、无漂移）
  9. dsh_profile    —— dsh-home/profiles/biz 存在，且 cordis.patch.yml 与模板逐字节一致
 10. mcp_server     —— mcp/business_server.py 可 py_compile，且 import mcp == 1.27.0
 11. dsh_runtime    —— 解析到 DSH 本体并 `--version` == 0.2.2-rc.5（缺失/版本不对 = FAIL，不 SKIP）

退出码：0 全部通过；1 有失败。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# 这些用例需要 Node 运行时（插件镜像/交叉校验），离线 Python 包不包含 node，
# 在 verify 阶段排除；生产机若要跑，另装 node 后执行 `pytest -m node`。
NODE_EXCLUDES = [
    "test_redteam_js_crosscheck",   # 若存在（node 桥）
]

REPORT_NAME = "verify-report.json"

#: WP13-B2b2：业务 MCP server 依赖的 SDK 版本（`mcp/business_server.py` 按 1.27.0 实测）。
MCP_PIN = "1.27.0"
#: DSH 本体版本（ADR 0001：冻结，换版本必须走评测门禁 + 回滚演练）。
DSH_VERSION_PIN = "0.2.2-rc.5"


def _check_dsh_runtime(hv: Path) -> dict:
    """解析 DSH 本体并跑 `--version`（缺失/版本不对 = FAIL，不 SKIP）。

    解析口径与启动器一致：`GOV_DSH_EXE`/`DSH_EXE` → 标准安装候选（复用
    `dsh.run_task.resolve_exe/resolve_cli`，不猜别的程序）。`--version` 的调用形态与
    `dsh.cmd` 相同：`<exe> --expose-internals <cli.js> --version`，Windows 需
    `ELECTRON_RUN_AS_NODE=1`。
    """
    env_exe = (os.environ.get("GOV_DSH_EXE") or os.environ.get("DSH_EXE") or "").strip()
    env_cli = (os.environ.get("GOV_DSH_CLI") or os.environ.get("DSH_CLI") or "").strip()
    info: dict = {"exe": env_exe, "cli": env_cli, "version": "", "ok": False, "detail": ""}

    try:
        if str(hv) not in sys.path:
            sys.path.insert(0, str(hv))
        from dsh.run_task import resolve_cli, resolve_exe  # noqa: PLC0415 - 装后才有的包
    except Exception as exc:  # noqa: BLE001 - 包缺失要报可操作的错
        info["detail"] = (
            f"cannot import dsh.run_task from {hv}: {type(exc).__name__}: {exc}"
        )
        return info

    if env_exe:
        exe = Path(env_exe)
    else:
        exe, err = resolve_exe()
        if exe is None:
            info["detail"] = (
                "DSH executable not found. Set GOV_DSH_EXE (and GOV_DSH_CLI), or install "
                f"the offline DSH payload (deploy/dsh-runtime/). Tried: {err}"
            )
            return info
    cli = Path(env_cli) if env_cli else resolve_cli(exe=exe)
    info["exe"], info["cli"] = str(exe), str(cli)

    if not exe.is_file():
        info["detail"] = f"DSH executable not a file: {exe} (set GOV_DSH_EXE)"
        return info

    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"  # 桌面版：让 electron 以 node 跑 cli.js
    env.pop("DSH_TELEMETRY_OTLP_URL", None)  # 离线：不往外部发遥测
    cmd = [str(exe), "--expose-internals", str(cli), "--version"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=env)
    except Exception as exc:  # noqa: BLE001
        info["detail"] = f"{type(exc).__name__}: {exc}\ncmd: {' '.join(cmd)}"
        return info

    out = (p.stdout or "") + (p.stderr or "")
    match = re.search(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?", p.stdout or "")
    version = match.group(0) if match else ""
    info["version"] = version
    info["ok"] = p.returncode == 0 and version == DSH_VERSION_PIN
    if info["ok"]:
        info["detail"] = f"DSH {version} at {exe}"
    else:
        info["detail"] = (
            f"DSH version mismatch: rc={p.returncode} got={version!r} "
            f"want={DSH_VERSION_PIN!r}\ncmd: {' '.join(cmd)}\n{out[-1500:]}"
        )
    return info


def run(cmd: list[str], cwd: Path, timeout: int = 900) -> tuple[int, str]:
    started = time.time()
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        out = (p.stdout or "") + (p.stderr or "")
        return p.returncode, out
    except subprocess.TimeoutExpired as exc:
        return 124, f"timeout after {exc.timeout}s"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--skip-pytest", action="store_true")
    args = ap.parse_args(argv)

    target = Path(args.target).resolve()
    app = target / "app"
    hv = app / "harness-v1"
    venv_py = target / ("venv/Scripts/python.exe" if os.name == "nt" else "venv/bin/python")
    checks: list[dict] = []
    t0 = time.time()

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail[-4000:]})
        print(f"[verify] {name}: {'PASS' if ok else 'FAIL'}")

    if not venv_py.is_file():
        add("venv", False, f"missing {venv_py}")
    else:
        add("venv", True, str(venv_py))

    # 1) imports
    if venv_py.is_file():
        code = (
            "import sys;"
            "sys.path.insert(0, r'%s/src');"
            "sys.path.insert(0, r'%s');"
            "import gov_harness, api.app, context.assembler, eval.gate, obs.trace_tree, training.dataset;"
            "import authz, authz.identity, supply.startup_guard;"
            "print('imports-ok')"
        ) % (hv, hv)
        rc, out = run([str(venv_py), "-c", code], cwd=app)
        add("imports", rc == 0 and "imports-ok" in out, out)

    versions = {}
    if venv_py.is_file():
        code = (
            "import json,importlib.metadata as m;"
            "names=['sqlalchemy','PyYAML','jsonschema','pytest','fastapi','starlette','uvicorn','httpx','pydantic'];"
            "print(json.dumps({n:m.version(n) for n in names}))"
        )
        rc, out = run([str(venv_py), "-c", code], cwd=app)
        if rc == 0:
            try:
                versions = json.loads(out.strip().splitlines()[-1])
            except Exception:
                versions = {"raw": out.strip()}

    # 2) policy compile（compile_json 无 --check：生成到临时文件后**按行尾归一化**比对；
    #    compile_rego 有 --check。归一化是必需的：Windows 与 Linux 的文本写出行尾不同，
    #    否则同一份包在 Linux 上会被判"不一致"（Linux 演练中实际踩到）。）
    if venv_py.is_file() and (hv / "policy" / "compile_json.py").is_file():
        import hashlib
        import tempfile

        def _norm_bytes(p: Path) -> bytes:
            return p.read_bytes().replace(b"\r\n", b"\n")

        tmpdir = Path(tempfile.mkdtemp(prefix="verify-policy-"))
        try:
            out_json = tmpdir / "policy.rules.json"
            rc1, out1 = run(
                [str(venv_py), "policy/compile_json.py", "--out", str(out_json)], cwd=hv
            )
            target_json = hv / "policy" / "policy.rules.json"
            same = (
                out_json.is_file() and target_json.is_file()
                and hashlib.sha256(_norm_bytes(out_json)).hexdigest()
                == hashlib.sha256(_norm_bytes(target_json)).hexdigest()
            )
            out1 += f"\ncompile_json deterministic match (LF-normalized): {same}"
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        rc2, out2 = run([str(venv_py), "policy/compile_rego.py", "--check"], cwd=hv)
        add("policy_compile", rc1 == 0 and same and rc2 == 0, out1 + out2)

    # 3) eval gate regression
    if venv_py.is_file() and (hv / "eval" / "gate.py").is_file():
        rc, out = run([str(venv_py), "eval/gate.py", "--suite", "regression"], cwd=hv)
        # 不要硬编码条数（回归集会增长，T29 加了 REG-015）：解析 "regressions: N/M" 且要求 N==M 且>0
        m = re.search(r"regressions:\s*(\d+)/(\d+)", out)
        all_pass = bool(m) and m.group(1) == m.group(2) and int(m.group(1)) > 0
        add("gate_regression", rc == 0 and all_pass, out)

    # 4) pytest（无 GPU 依赖；排除 node 跨界用例）
    if not args.skip_pytest and venv_py.is_file():
        cmd = [str(venv_py), "-m", "pytest", "harness-v1/tests", "-q"]
        for kw in NODE_EXCLUDES:
            cmd += ["--deselect", kw]
        rc, out = run(cmd, cwd=app)
        tail = out.strip().splitlines()[-1] if out.strip() else ""
        add("pytest", rc == 0, tail + "\n" + out[-2000:])

    # 5) 版本与指纹
    fp = ""
    try:
        import hashlib
        fp = "sha256:" + hashlib.sha256((hv / "policy" / "policy.yaml").read_bytes()).hexdigest()
    except Exception:
        fp = "n/a"
    add("policy_fingerprint", bool(fp and fp != "n/a"), fp)

    # 6) authz（身份适配器）：签发 + 校验往返。防止"装了但 authz 没进包"这类漂移。
    if venv_py.is_file() and (hv / "authz" / "identity.py").is_file():
        code = (
            "import sys;"
            "sys.path.insert(0, r'%s/src');"
            "sys.path.insert(0, r'%s');"
            "from authz.identity import issue_hs256, HMACTokenProvider;"
            "c={'tenant_id':'t-verify','user_id':'u-verify','roles':['admin'],"
            "'clearance':'internal','dept':'d1','iss':'gov-verify','aud':'gov-api'};"
            "tok=issue_hs256(c,'verify-secret',ttl_s=60);"
            "p=HMACTokenProvider('verify-secret',issuer='gov-verify',audience='gov-api')"
            ".authenticate({'authorization':'Bearer '+tok});"
            "assert p.tenant_id=='t-verify' and p.user_id=='u-verify', p;"
            "print('authz-ok')"
        ) % (hv, hv)
        rc, out = run([str(venv_py), "-c", code], cwd=app)
        add("authz", rc == 0 and "authz-ok" in out, out)
    else:
        add("authz", False, f"missing {hv / 'authz' / 'identity.py'}")

    # 7) DSH 接线文件（WP13-B2b2）：dsh/ 与 mcp/ 必须**真的**进包。
    # 缺任一 → DSH 路径起不来（profile 找不到 mcp/business_server.py 或 home 部署不了）。
    dsh_files = [
        "dsh/__init__.py",
        "dsh/setup_home.py",
        "dsh/run_task.py",
        "dsh/profile/cordis.patch.yml",
        "dsh/policy.dsh.rules.json",
        "mcp/business_server.py",
    ]
    absent = [rel for rel in dsh_files if not (hv / rel).is_file()]
    add(
        "dsh_files",
        not absent,
        "ok: dsh/ + mcp/ 已入包 (6 files)" if not absent else "missing: " + ", ".join(absent),
    )

    # 8) DSH home（setup_home --check）：安装脚本已经部署过，这里只验证**无漂移**。
    dsh_home = hv / "dsh" / "dsh-home"
    dsh_setup = hv / "dsh" / "setup_home.py"
    dsh_setup_info: dict = {}
    if venv_py.is_file() and dsh_setup.is_file():
        rc, out = run(
            [str(venv_py), str(dsh_setup), "--check", "--home", str(dsh_home), "--json"],
            cwd=hv,
        )
        start, end = out.find("{"), out.rfind("}")
        if 0 <= start < end:
            try:
                dsh_setup_info = json.loads(out[start : end + 1])
            except Exception as exc:  # noqa: BLE001 - 解析失败也要留原因
                dsh_setup_info = {"_parse_error": f"{type(exc).__name__}: {exc}", "raw": out[-800:]}
        ok = rc == 0 and dsh_setup_info.get("ok") is True
        detail = json.dumps(
            {k: dsh_setup_info.get(k) for k in ("home", "ok", "check", "template_sha256", "home_patch_sha256")},
            ensure_ascii=False,
        )
        if not ok:
            detail += "\n" + out[-1200:]
        add("dsh_home", ok, detail)
    else:
        add("dsh_home", False, f"missing {dsh_setup}")

    # 9) DSH profile：目录存在 + home 副本与模板**逐字节**一致（模板是单一来源）。
    profile_dir = dsh_home / "profiles" / "biz"
    template = hv / "dsh" / "profile" / "cordis.patch.yml"
    home_patch = profile_dir / "cordis.patch.yml"
    need = [
        profile_dir / "cordis.yml",
        profile_dir / "package.json",
        home_patch,
        profile_dir / "node_modules" / "@gov" / "pre-execute" / "package.json",
        profile_dir / "node_modules" / "@gov" / "approval" / "package.json",
    ]
    profile_missing = [str(p) for p in need if not p.is_file()]
    same_bytes = False
    if template.is_file() and home_patch.is_file():
        same_bytes = template.read_bytes() == home_patch.read_bytes()
    add(
        "dsh_profile",
        not profile_missing and same_bytes,
        "profile=%s template==home:%s%s"
        % (profile_dir, same_bytes, "" if not profile_missing else f" missing={profile_missing}"),
    )

    # 10) 业务 MCP server 可编译 + SDK 可导入（版本 pin 1.27.0）。
    mcp_server = hv / "mcp" / "business_server.py"
    if venv_py.is_file() and mcp_server.is_file():
        compile_code = (
            "import py_compile,tempfile,os;"
            "p=r'%s';"
            "d=tempfile.mkdtemp(prefix='verify-mcp-');"
            "py_compile.compile(p, cfile=os.path.join(d,'business_server.pyc'), doraise=True);"
            "print('py_compile-ok')"
        ) % (mcp_server,)
        rc1, out1 = run([str(venv_py), "-c", compile_code], cwd=app)
        import_code = (
            "import importlib.metadata as m;"
            "import mcp;"
            "from mcp.server import Server;"
            "from mcp.server.stdio import stdio_server;"
            "print('mcp-ok', m.version('mcp'))"
        )
        rc2, out2 = run([str(venv_py), "-c", import_code], cwd=app)
        mcp_ver = ""
        match = re.search(r"mcp-ok\s+(\S+)", out2)
        if match:
            mcp_ver = match.group(1)
        add(
            "mcp_server",
            rc1 == 0 and "py_compile-ok" in out1 and rc2 == 0 and mcp_ver == MCP_PIN,
            out1 + out2,
        )
    else:
        add("mcp_server", False, f"missing {mcp_server}")

    # 11) DSH 本体版本（缺失 / 版本不对 = **FAIL**，不是 SKIP）。
    # 版本口径与 ADR 0001 一致：冻结 0.2.2-rc.5；换版本必须走评测门禁 + 回滚演练。
    dsh_runtime = _check_dsh_runtime(hv)
    add("dsh_runtime", dsh_runtime["ok"], dsh_runtime["detail"])

    info_path = target / "install-info.json"
    info = {}
    if info_path.is_file():
        try:
            info = json.loads(info_path.read_text(encoding="utf-8-sig"))
        except Exception as exc:  # 不因 install-info 解析失败而丢掉报告
            info = {"_error": f"{type(exc).__name__}: {exc}"}

    report = {
        "target": str(target),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_s": round(time.time() - t0, 1),
        "install_info": info,
        "versions": versions,
        "policy_fingerprint": fp,
        "dsh": {
            "runtime": dsh_runtime,
            "home": dsh_setup_info.get("home") or str(dsh_home),
            "profile": str(profile_dir),
            "template_sha256": dsh_setup_info.get("template_sha256"),
            "home_patch_sha256": dsh_setup_info.get("home_patch_sha256"),
            "mcp_pin": MCP_PIN,
        },
        "checks": checks,
        "passed": all(c["ok"] for c in checks),
        "excluded": NODE_EXCLUDES,
        "excluded_reason": "需要 Node 运行时（插件镜像/交叉校验）；离线 Python 包不含 node",
    }
    (target / REPORT_NAME).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[verify] report: {target / REPORT_NAME}")
    print(f"[verify] {'PASS' if report['passed'] else 'FAIL'} ({report['elapsed_s']}s)")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
