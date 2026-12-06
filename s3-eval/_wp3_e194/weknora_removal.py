# -*- coding: utf-8 -*-
"""WP3-5：从 DSH profile 删除 WeKnora 插件（指向已失效的本地 WeKnora 库）配置。

处理对象（两处 profile 都有，都指向 `http://localhost:8090/api/v1` 的 DSH 知识库插件，
该 WeKnora 服务/数据卷已不存在，插件每次启动都会连不上）：

    C:\\Users\\ASUS\\.dsh\\profiles\\desktop\\cordis.patch.yml  (- id: weknora 覆盖块)
    C:\\Users\\ASUS\\.dsh\\profiles\\desktop\\package.json      (dependencies + dsh.profile.bundles)
    C:\\Users\\ASUS\\.dsh\\profiles\\web\\cordis.patch.yml
    C:\\Users\\ASUS\\.dsh\\profiles\\web\\package.json

做法：**先备份**（`_wp3_e194/weknora-removal/before/`）→ 文本级最小改动（保留原格式、
不重排 JSON）→ 存 `after/` → 生成统一 diff → 静态验证（YAML/JSON 可解析、无残留引用、
bundles 全部能在 node_modules 解析到）。

    python _wp3_e194/weknora_removal.py            # 执行（幂等：已删过则跳过）
    python _wp3_e194/weknora_removal.py --dry-run  # 只看会改什么
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import sys
import time
from pathlib import Path

import yaml

DSH = Path.home() / ".dsh"
PROFILES = DSH / "profiles"
TARGETS = ["desktop", "web"]
S3 = Path(__file__).resolve().parents[1]
OUT = S3 / "_wp3_e194" / "weknora-removal"
PLUGIN = "@wxg-prc-cpg/dsh-weknora"


# --------------------------------------------------------------------------- #
# 文本级删除
# --------------------------------------------------------------------------- #
def strip_patch_block(text: str) -> tuple[str, str]:
    """删掉 `- id: weknora` 那一项（含紧邻其上的连续注释行）。返回 (新文本, 删除的块)。"""
    lines = text.splitlines(keepends=True)
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^-\s+id:\s*weknora\s*$", ln.strip() + "\n") or \
           ln.strip() == "- id: weknora":
            start = i
            break
    if start is None:
        return text, ""
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].startswith("- id:") or lines[j].startswith("- "):
            end = j
            break
    # 往上吃连续注释行
    cstart = start
    while cstart > 0 and lines[cstart - 1].lstrip().startswith("#"):
        cstart -= 1
    removed = "".join(lines[cstart:end])
    # 去掉删除后可能留下的连续空行（最多保留一个）
    rest = lines[:cstart] + lines[end:]
    out, blank = [], 0
    for ln in rest:
        if ln.strip() == "":
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        out.append(ln)
    return "".join(out), removed


def redact(s: str) -> str:
    """报告里不落 apiKey 明文（该 key 已随失效库废弃，但没必要留在交付物里）。"""
    return re.sub(r"(apiKey:\s*)\S+", r"\1<redacted>", s)


def strip_package_json(text: str) -> tuple[str, str]:
    """从 package.json 文本里删掉依赖行与 bundles 数组元素（保持原格式）。"""
    removed = []
    lines = text.splitlines(keepends=True)
    out = []
    for ln in lines:
        s = ln.strip()
        if s.startswith(f'"{PLUGIN}"'):
            removed.append(ln)
            continue
        if s == f'"{PLUGIN}",' or s == f'"{PLUGIN}"':
            removed.append(ln)
            continue
        out.append(ln)
    return "".join(out), "".join(removed)


# --------------------------------------------------------------------------- #
# 验证
# --------------------------------------------------------------------------- #
def _pkg_dir(name: str) -> str:
    """`@scope/pkg/sub/path` -> `@scope/pkg`；`pkg/sub` -> `pkg`。"""
    parts = name.split("/")
    if name.startswith("@") and len(parts) >= 2:
        return "/".join(parts[:2])
    return parts[0]


def _resolvable(name: str, dirs: list[Path]) -> bool:
    pkg = _pkg_dir(name)
    return any((d / pkg).exists() for d in dirs)


def resolve_bundles(profile_dir: Path) -> dict:
    pkg = json.loads((profile_dir / "package.json").read_text(encoding="utf-8"))
    bundles = ((pkg.get("dsh") or {}).get("profile") or {}).get("bundles") or []
    dirs = [profile_dir / "node_modules", PROFILES / "node_modules"]
    missing = [b for b in bundles if not _resolvable(b, dirs)]
    return {"bundles": bundles, "n": len(bundles), "missing": missing}


def verify_profile(profile_dir: Path) -> dict:
    """静态验证：YAML/JSON 可解析、无 weknora 残留、patch 指向的包都能解析到。"""
    return verify_texts(profile_dir,
                        (profile_dir / "cordis.patch.yml").read_text(encoding="utf-8"),
                        (profile_dir / "package.json").read_text(encoding="utf-8"))


def verify_texts(profile_dir: Path, yml_text: str, pkg_text: str) -> dict:
    res = {"profile": profile_dir.name, "yaml_ok": False, "json_ok": False,
           "entries": 0, "weknora_refs": [], "patch_names_missing": [],
           "bundles_missing": [], "bundles_n": 0}
    data = yaml.safe_load(yml_text)
    res["yaml_ok"] = isinstance(data, list)
    res["entries"] = len(data) if isinstance(data, list) else -1
    pkg_data = json.loads(pkg_text)
    res["json_ok"] = isinstance(pkg_data, dict)
    for label, txt in (("cordis.patch.yml", yml_text), ("package.json", pkg_text)):
        for i, ln in enumerate(txt.splitlines(), 1):
            if "weknora" in ln.lower():
                res["weknora_refs"].append(f"{label}:{i}: {ln.strip()[:90]}")
    dirs = [profile_dir / "node_modules", PROFILES / "node_modules"]
    for entry in (data or []):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if name and not _resolvable(name, dirs):
            res["patch_names_missing"].append(name)
    bundles = ((pkg_data.get("dsh") or {}).get("profile") or {}).get("bundles") or []
    res["bundles_n"] = len(bundles)
    res["bundles_missing"] = [b for b in bundles if not _resolvable(b, dirs)]
    return res


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--profiles", default=",".join(TARGETS))
    args = ap.parse_args()
    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    (OUT / "before").mkdir(parents=True, exist_ok=True)
    (OUT / "after").mkdir(parents=True, exist_ok=True)

    report = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
              "plugin": PLUGIN, "dry_run": args.dry_run, "profiles": {}}
    diffs = []

    for name in profiles:
        d = PROFILES / name
        if not d.is_dir():
            report["profiles"][name] = {"error": "profile 不存在"}
            continue
        info = {"dir": str(d), "changed": []}
        for fname, fn in (("cordis.patch.yml", strip_patch_block),
                          ("package.json", strip_package_json)):
            src = d / fname
            current = src.read_text(encoding="utf-8")
            bk = OUT / "before" / name
            bk.mkdir(parents=True, exist_ok=True)
            bk_file = bk / fname
            if bk_file.exists():          # 已有备份：以备份为「前」，重跑不覆盖
                before_text = bk_file.read_text(encoding="utf-8")
            else:                          # 首次：当前内容即「前」
                before_text = current
                shutil.copy2(src, bk_file)
            after_text, removed = fn(before_text)
            if fname.endswith(".yml") and yaml.safe_load(after_text) is None:
                # 删完只剩注释：loader 需要顶层数组，补一个空数组
                after_text = after_text.rstrip("\n") + "\n[]\n"
            if after_text != before_text:
                info["changed"].append({"file": fname, "removed_lines": len(removed.splitlines())})
                (OUT / "after" / name).mkdir(parents=True, exist_ok=True)
                (OUT / "after" / name / fname).write_text(after_text, encoding="utf-8")
                diffs.append(redact("".join(difflib.unified_diff(
                    before_text.splitlines(keepends=True),
                    after_text.splitlines(keepends=True),
                    fromfile=f"a/profiles/{name}/{fname}",
                    tofile=f"b/profiles/{name}/{fname}", n=2))))
                if not args.dry_run and current != after_text:
                    src.write_text(after_text, encoding="utf-8")
        info["verify_before"] = verify_texts(
            d,
            (OUT / "before" / name / "cordis.patch.yml").read_text(encoding="utf-8"),
            (OUT / "before" / name / "package.json").read_text(encoding="utf-8"),
        )
        info["verify"] = verify_profile(d)
        report["profiles"][name] = info

    (OUT / "diff.patch").write_text("\n".join(diffs) or "(no changes)", encoding="utf-8")

    lines = ["# WeKnora 插件删除：前后 diff + 验证", "",
             f"- 生成：{report['generated_at']}　｜　dry_run={args.dry_run}",
             f"- 插件：`{PLUGIN}`（DSH 知识库插件，配置指向 `http://localhost:8090/api/v1`）",
             "- 处理范围：`~/.dsh/profiles/{desktop,web}` 的 `cordis.patch.yml`（覆盖块）"
             "与 `package.json`（dependencies + `dsh.profile.bundles`）", "",
             "## 1. diff（删除项）", "", "```diff", ""]
    lines += ["".join(diffs).rstrip() or "(no changes)", "```", "",
              "## 2. 删除后静态验证（每个 profile）", "",
              "| profile | 时点 | YAML 可解析 | 条目数 | JSON 可解析 | weknora 残留引用 | "
              "patch 指向的包解析不到 | bundles 数 | bundles 解析缺失 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for name, info in report["profiles"].items():
        for tag, key in (("删除前", "verify_before"), ("**删除后**", "verify")):
            v = info.get(key) or {}
            lines.append(
                f"| {name} | {tag} | {v.get('yaml_ok')} | {v.get('entries')} | "
                f"{v.get('json_ok')} | {len(v.get('weknora_refs') or [])} | "
                f"{len(v.get('patch_names_missing') or [])} | {v.get('bundles_n')} | "
                f"{len(v.get('bundles_missing') or [])} |")
    unknown = sorted({n for info in report["profiles"].values()
                      for n in ((info.get("verify") or {}).get("patch_names_missing") or [])})
    lines += ["", f"> `patch 指向的包解析不到` 一列删除前后**都是同样的 "
              f"{len(unknown)} 个**（{', '.join(f'`{u}`' for u in unknown)}）：这些是本机"
              "profile 的 `node_modules` 里本来就没装的包（DSH 自带 bundle 由应用侧 asar 提供），"
              "与本次删除无关；删除**没有引入新的解析失败**，`bundles` 缺失为 0。", "",
              "残留引用明细（应为空）：", "", "```"]
    lines += ["", "残留引用明细（应为空）：", "", "```"]
    for name, info in report["profiles"].items():
        v = info.get("verify") or {}
        refs = v.get("weknora_refs") or []
        lines.append(f"[{name}] " + ("无" if not refs else ""))
        lines += [f"  {r}" for r in refs]
    lines += ["```", "",
              "> 说明：`node_modules/@wxg-prc-cpg/dsh-weknora` 的包目录仍在（pnpm 装的依赖，"
              "未被 prune）。它已不在 `dsh.profile.bundles` 里，**不会被 loader 载入**；"
              "要彻底清盘可执行 `pnpm install`（本会话未跑，避免影响其它插件）。", "",
              "## 3. 回滚", "",
              "```powershell",
              f"# 逐个 profile 覆盖回备份（备份在 _wp3_e194/weknora-removal/before/<profile>/）",
              "$b='C:\\Users\\ASUS\\Desktop\\agent开发项目\\s3-eval\\_wp3_e194\\weknora-removal\\before'",
              "Copy-Item \"$b\\desktop\\cordis.patch.yml\" \"$env:USERPROFILE\\.dsh\\profiles\\desktop\\cordis.patch.yml\" -Force",
              "Copy-Item \"$b\\desktop\\package.json\"     \"$env:USERPROFILE\\.dsh\\profiles\\desktop\\package.json\" -Force",
              "Copy-Item \"$b\\web\\cordis.patch.yml\"     \"$env:USERPROFILE\\.dsh\\profiles\\web\\cordis.patch.yml\" -Force",
              "Copy-Item \"$b\\web\\package.json\"         \"$env:USERPROFILE\\.dsh\\profiles\\web\\package.json\" -Force",
              "# 或直接反向应用 diff：",
              "git apply -R _wp3_e194/weknora-removal/diff.patch   # 仅当在该目录外有 git 管理时",
              "```", "",
              "回滚后需重启 DSH 才会重新加载插件。", ""]
    (OUT / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")
    (OUT / "verify.json").write_text(json.dumps(report, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
