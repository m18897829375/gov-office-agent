#!/usr/bin/env bash
# 离线安装（Linux 生产；Windows 开发机用 install.ps1）
#
#   ./install.sh --target /opt/gov --verify
#   ./install.sh --target /opt/gov --rollback
#
# 安装期禁止联网：pip 一律 --no-index --find-links <bundle>/wheels
set -euo pipefail

TARGET=""; PYTHON="python3"; BUNDLE=""; OFFLINE=1; VERIFY=0; ROLLBACK=0; FAIL_AFTER=0; SKIP_PYTEST=0
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() { sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target) TARGET="$2"; shift 2;;
    --python) PYTHON="$2"; shift 2;;
    --bundle) BUNDLE="$2"; shift 2;;
    --offline) OFFLINE=1; shift;;
    --verify) VERIFY=1; shift;;
    --skip-pytest) SKIP_PYTEST=1; shift;;
    --rollback) ROLLBACK=1; shift;;
    --fail-after-install) FAIL_AFTER=1; shift;;   # 仅演练用
    -h|--help) usage;;
    *) echo "unknown arg: $1" >&2; usage;;
  esac
done
[[ -n "$TARGET" ]] || { echo "missing --target" >&2; exit 1; }
[[ -n "$BUNDLE" ]] || BUNDLE="$SCRIPT_DIR/bundle"
# 只解析成绝对路径，**不创建**：平台断言失败时不能留下空目录
case "$TARGET" in
  /*) : ;;
  *) TARGET="$PWD/$TARGET" ;;
esac

VENV="$TARGET/venv"; APP="$TARGET/app"; BACKUP="$TARGET/backup"
INFO="$TARGET/install-info.json"; PREV_INFO="$TARGET/install-info.prev.json"
TREE="$BUNDLE/tree"; REQS="$BUNDLE/requirements.txt"; REPORT="$TARGET/verify-report.json"
WHEELS=""; MANIFEST=""; PY_TAG=""; PLATFORM=""

note() { echo "[install] $*"; }
die() { echo "[install] FAIL: $*" >&2; exit 1; }

if [[ "$ROLLBACK" == "1" ]]; then
  [[ -d "$BACKUP/app" ]] || die "no backup at $BACKUP/app"
  [[ -f "$PREV_INFO" ]] || die "no $PREV_INFO"
  rm -rf "$APP"; cp -a "$BACKUP/app" "$APP"; cp -a "$PREV_INFO" "$INFO"
  note "rollback done -> $INFO"; exit 0
fi

# ---- preflight（平台断言：Windows 包不许装到 Linux）
manifest_field() { "$PYTHON" -c 'import json,sys;print(json.load(open(sys.argv[1]))[sys.argv[2]])' "$1" "$2"; }

[[ "$(uname -s)" == "Linux" ]] || die "install.sh is for Linux; on Windows use install.ps1"
command -v "$PYTHON" >/dev/null || die "python not found: $PYTHON"
"$PYTHON" - <<'PY' || die "python >= 3.11 required"
import sys
raise SystemExit(0 if sys.version_info[:2] >= (3, 11) else 1)
PY
PYVER="$("$PYTHON" -c 'import sys;print("%d.%d"%sys.version_info[:2])')"
PY_TAG="$("$PYTHON" -c 'import sys;print("cp%d%d"%sys.version_info[:2])')"

MANIFEST="$BUNDLE/manifest-linux-$PY_TAG.json"
if [[ ! -f "$MANIFEST" ]]; then
  if [[ -f "$BUNDLE/manifest.json" ]]; then
    OTHER="$(manifest_field "$BUNDLE/manifest.json" platform 2>/dev/null || echo unknown)"
    die "REFUSING: bundle platform is '$OTHER', not linux-x86_64. Windows bundle cannot be installed on Linux; rebuild with: python build_bundle.py --profiles linux --linux-pythons ${PYVER/./}"
  fi
  AVAIL="$(ls "$BUNDLE"/manifest-linux-*.json 2>/dev/null | xargs -r -n1 basename | tr '\n' ' ')"
  die "no Linux bundle for python $PYVER (expect manifest-linux-$PY_TAG.json); available: ${AVAIL:-none}"
fi
[[ -d "$TREE" ]] || die "bundle tree missing: $TREE"
PLATFORM="$(manifest_field "$MANIFEST" platform)"
[[ "$PLATFORM" == "linux-x86_64" ]] || die "REFUSING: manifest platform=$PLATFORM, expected linux-x86_64"
WHEELS="$BUNDLE/$(manifest_field "$MANIFEST" wheels_dir)"
[[ -d "$WHEELS" ]] || die "wheels dir missing: $WHEELS"
if ls "$WHEELS"/*amd64.whl >/dev/null 2>&1 || ls "$WHEELS"/*win*.whl >/dev/null 2>&1; then
  die "REFUSING: wheels dir '$WHEELS' contains Windows wheels; wrong profile"
fi
FREE_KB="$(df -Pk "$(dirname "$TARGET")" | awk 'NR==2{print $4}')"
[[ "$FREE_KB" -ge 2097152 ]] || die "requires >= 2 GB free, have $((FREE_KB/1024)) MB"
note "preflight ok: python $PYVER ($PY_TAG), platform $PLATFORM, wheels $(basename "$WHEELS"), free $((FREE_KB/1024)) MB"

# 断言通过后才创建目标目录
mkdir -p "$TARGET"

# ---- backup
if [[ -f "$INFO" ]]; then
  rm -rf "$BACKUP"; mkdir -p "$BACKUP"
  [[ -d "$APP" ]] && cp -a "$APP" "$BACKUP/app"
  cp -a "$INFO" "$PREV_INFO"
  note "backup saved"
fi

restore_previous() {
  if [[ -d "$BACKUP/app" ]]; then
    rm -rf "$APP"; cp -a "$BACKUP/app" "$APP"
    [[ -f "$PREV_INFO" ]] && cp -a "$PREV_INFO" "$INFO"
    note "restored previous app; venv kept at $VENV" >&2
  else
    note "no previous app to restore (fresh install)" >&2
  fi
}
# 任何非零退出（命令失败或 die）都回滚到上一版
_on_exit() {
  local rc=$?
  if [[ $rc -ne 0 ]]; then restore_previous; fi
  exit $rc
}
trap _on_exit EXIT

# ---- venv
if [[ ! -x "$VENV/bin/python" ]]; then
  note "creating venv: $VENV"
  "$PYTHON" -m venv "$VENV"
fi
VPY="$VENV/bin/python"

# ---- offline pip
[[ -f "$REQS" ]] || die "bundle requirements.txt missing"
export PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1
note "offline install: pip --no-index --find-links wheels -r requirements.txt"
"$VPY" -m pip install --no-index --find-links "$WHEELS" -r "$REQS" --quiet
[[ "${PIP_NO_INDEX:-}" == "1" ]] || die "offline assertion failed: PIP_NO_INDEX"

# ---- copy tree
rm -rf "$APP"; mkdir -p "$APP"
cp -a "$TREE/harness-v1" "$APP/harness-v1"
[[ -d "$TREE/agent-eval-v1" ]] && cp -a "$TREE/agent-eval-v1" "$APP/agent-eval-v1"
[[ -d "$TREE/s3-eval" ]] && cp -a "$TREE/s3-eval" "$APP/s3-eval"
note "tree copied -> $APP"

# ---- 让装好的 venv 里任何 python 都能 import 我们的包（运维脚本/verify 用）
# 否则裸跑 `python -c "import api.app"` 会缺 gov_harness（src 不在 path 上）。
SITE="$("$VPY" -c 'import sysconfig;print(sysconfig.get_paths()["purelib"])')"
printf '%s\n%s\n' "$APP/harness-v1" "$APP/harness-v1/src" > "$SITE/gov-harness.pth"
note "installed path hook: $SITE/gov-harness.pth"

# ---- DSH 隔离 home（WP13-B2b2）：profile / 插件副本 / 派生策略（幂等，可重复跑）
# dsh/ 已随 tree 入包，但 dsh-home 是**运行期状态**（不进包）：这里按目标机路径部署一份。
DSH_REPO="$APP/harness-v1"
DSH_HOME="$DSH_REPO/dsh/dsh-home"
export GOV_DSH_REPO="$DSH_REPO"
export GOV_DSH_HOME="$DSH_HOME"
[[ -f "$DSH_REPO/dsh/setup_home.py" ]] || die "dsh/setup_home.py missing in tree (DSH wiring not packaged)"
note "deploying DSH home: $DSH_HOME (profile biz)"
"$VPY" "$DSH_REPO/dsh/setup_home.py" --home "$DSH_HOME" --json > "$TARGET/dsh-setup.json" \
  || die "dsh/setup_home.py failed (see $TARGET/dsh-setup.json)"
note "DSH home ready: $DSH_HOME/profiles/biz"

[[ "$FAIL_AFTER" == "1" ]] && die "drill: forced failure after install (rollback test)"

# ---- install-info
SHA="$(sha256sum "$MANIFEST" | awk '{print $1}')"
PY_ACTUAL="$("$VPY" -c 'import sys;print(sys.version.split()[0])')"
NWHEELS="$(find "$WHEELS" -name '*.whl' | wc -l | tr -d ' ')"
cat > "$INFO" <<JSON
{
  "app_version": "harness-v1+m6/m7a",
  "installed_at": "$(date -Iseconds)",
  "target": "$TARGET",
  "bundle": "$BUNDLE",
  "manifest_sha256": "$SHA",
  "python": "$PY_ACTUAL",
  "python_tag": "$PY_TAG",
  "platform": "$PLATFORM",
  "wheels_dir": "$(basename "$WHEELS")",
  "wheels": $NWHEELS,
  "previous_version": $( [[ -f "$PREV_INFO" ]] && "$VPY" -c "import json;print(json.dumps(json.load(open('$PREV_INFO'))['app_version']))" || echo null ),
  "dsh_repo": "$DSH_REPO",
  "dsh_home": "$DSH_HOME",
  "dsh_profile": "biz",
  "dsh_setup_home": true,
  "offline": true
}
JSON
note "install-info written"

# ---- systemd 单元（Linux 生产）。有写权限（root 或显式 GOV_SYSTEMD_UNIT_DIR）才装，
#      否则只打印命令：演练机/容器里不该因为没 systemd 而让安装失败。
UNIT_SRC="$SCRIPT_DIR/systemd"
UNIT_DIR="${GOV_SYSTEMD_UNIT_DIR:-/etc/systemd/system}"
if [[ -d "$UNIT_SRC" ]]; then
  if [[ -d "$UNIT_DIR" && ( -w "$UNIT_DIR" || "$(id -u)" == "0" ) ]]; then
    if install -m 0644 "$UNIT_SRC"/*.service "$UNIT_DIR"/; then
      note "systemd units installed -> $UNIT_DIR (run: systemctl daemon-reload)"
    else
      note "WARN: could not install systemd units to $UNIT_DIR (install continues)"
    fi
  else
    note "systemd units NOT installed (no write access to $UNIT_DIR); run:"
    note "  sudo install -m 0644 $UNIT_SRC/*.service $UNIT_DIR/ && sudo systemctl daemon-reload"
  fi
fi

# ---- verify
if [[ "$VERIFY" == "1" ]]; then
  note "running verify_install.py"
  VOPTS=(--target "$TARGET")
  [[ "$SKIP_PYTEST" == "1" ]] && VOPTS+=(--skip-pytest)
  "$VPY" "$SCRIPT_DIR/verify_install.py" "${VOPTS[@]}" || die "verify failed (see $REPORT)"
fi

trap - EXIT
unset PIP_NO_INDEX PIP_DISABLE_PIP_VERSION_CHECK
note "install done: $TARGET (offline, verify=$VERIFY)"
