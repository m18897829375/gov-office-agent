#!/usr/bin/env bash
# DSH（DeepSeek Harness）离线 payload 安装器（Linux）
#
#   ./install_dsh.sh --payload /root/offline/dsh-0.2.2-rc.5-linux-x64.tar.gz --target /opt/deepseek-harness
#   ./install_dsh.sh --payload /root/offline/deepseek-harness     # 直接给一个已装好的目录
#   ./install_dsh.sh --verify-only --target /opt/deepseek-harness # 只校验版本
#   ./install_dsh.sh --payload ... --env-file /etc/gov/gov.env    # 顺带写 GOV_DSH_EXE/CLI
#
# **DSH 本体不进 bundle**（约 1.08 GB，bundle 只有几十 MB）：本脚本只负责把已经拿到的
# 离线 payload 装到目标机并校验版本，**不下载、不伪造安装成功**。
#
# 版本口径（ADR 0001）：冻结 0.2.2-rc.5。换版本必须走评测门禁 + 回滚演练。
#
# ⚠ 未在真实 Linux DSH 发行包上验证过（本机只有 Windows 桌面版 rc.5）：
#   CLI 调用形态沿用桌面版（<exe> --expose-internals <cli.js> --version）。若官方 Linux 包
#   布局不同，脚本会**明确失败**并回显原始输出，此时请手工确认后设 GOV_DSH_EXE/GOV_DSH_CLI。
set -euo pipefail

PAYLOAD=""
TARGET="/opt/deepseek-harness"
ENV_FILE=""
VERIFY_ONLY=0
FORCE=0
VERSION_PIN="0.2.2-rc.5"
CMD_REL="resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js"
EXE_NAMES=("deepseek-harness" "DeepSeek Harness" "deepseek-harness.exe")

note() { echo "[dsh-install] $*"; }
fail() { echo "[dsh-install] FAIL: $*" >&2; exit 1; }

usage() {
  sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
  exit 1
}

show_steps() {
  note "本包**不含** DSH 本体（约 1.08 GB，独立离线 payload）。如何拿到 payload："
  note "  1) 从有网的同架构机器安装 0.2.2-rc.5，把安装目录整体打包（推荐：可复算、无安装器参数）"
  note "     tar -C /opt/deepseek-harness -czf dsh-0.2.2-rc.5-linux-x64.tar.gz ."
  note "  2) 官方离线安装包：解出目录后按 1) 打包，或用 --payload <目录> 直接给目录"
  note "  3) 已装好的目录：--payload <目录>"
  note "装好后在 /etc/gov/gov.env 里设："
  note "  GOV_DSH_EXE=$TARGET/deepseek-harness"
  note "  GOV_DSH_CLI=$TARGET/$CMD_REL"
  exit 2
}

find_exe() {
  local root="$1" name
  for name in "${EXE_NAMES[@]}"; do
    if [[ -f "$root/$name" ]]; then echo "$root/$name"; return 0; fi
  done
  return 1
}

probe_version() {
  local exe="$1" cli="$2"
  ELECTRON_RUN_AS_NODE=1 DSH_TELEMETRY_OTLP_URL= "$exe" --expose-internals "$cli" --version 2>&1 || true
}

assert_dsh() {
  local root="$1" exe cli out ver
  exe="$(find_exe "$root")" || fail "找不到 DSH 可执行文件：$root（期望 ${EXE_NAMES[*]}）"
  cli="$root/$CMD_REL"
  out="$(probe_version "$exe" "$cli")"
  ver="$(printf '%s' "$out" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?' | head -n1 || true)"
  if [[ "$ver" != "$VERSION_PIN" ]]; then
    fail "版本校验失败：got='$ver' want='$VERSION_PIN'
原始输出：$out
若 payload 布局不同（非 electron + cli.js），请手工确认后设 GOV_DSH_EXE / GOV_DSH_CLI。"
  fi
  note "版本校验通过：$ver"
  note "GOV_DSH_EXE=$exe"
  note "GOV_DSH_CLI=$cli"
  DSH_EXE_RESOLVED="$exe"
  DSH_CLI_RESOLVED="$cli"
}

update_env_file() {
  local path="$1" exe="$2" cli="$3" tmp
  mkdir -p "$(dirname "$path")"
  tmp="$(mktemp)"
  [[ -f "$path" ]] && grep -vE '^[[:space:]]*GOV_DSH_(EXE|CLI)=' "$path" > "$tmp" || true
  printf 'GOV_DSH_EXE=%s\nGOV_DSH_CLI=%s\n' "$exe" "$cli" >> "$tmp"
  install -m 0640 "$tmp" "$path"
  rm -f "$tmp"
  note "已写入 $path（GOV_DSH_EXE / GOV_DSH_CLI）"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --payload) PAYLOAD="$2"; shift 2;;
    --target) TARGET="$2"; shift 2;;
    --env-file) ENV_FILE="$2"; shift 2;;
    --verify-only) VERIFY_ONLY=1; shift;;
    --force) FORCE=1; shift;;
    -h|--help) usage;;
    *) echo "unknown arg: $1" >&2; usage;;
  esac
done

if [[ "$VERIFY_ONLY" == "1" ]]; then
  note "verify only: $TARGET"
  assert_dsh "$TARGET"
  exit 0
fi

[[ -n "$PAYLOAD" ]] || show_steps
[[ -e "$PAYLOAD" ]] || fail "payload 不存在：$PAYLOAD"

if [[ -d "$PAYLOAD" ]]; then
  note "payload 是目录：复制 -> $TARGET"
  [[ -d "$TARGET" && "$FORCE" == "1" ]] && rm -rf "$TARGET"
  mkdir -p "$TARGET"
  cp -a "$PAYLOAD"/. "$TARGET"/
elif [[ "$PAYLOAD" == *.tar.gz || "$PAYLOAD" == *.tgz || "$PAYLOAD" == *.tar.xz ]]; then
  note "payload 是 tar 包：解包 -> $TARGET"
  [[ -d "$TARGET" && "$FORCE" == "1" ]] && rm -rf "$TARGET"
  mkdir -p "$TARGET"
  tar -xf "$PAYLOAD" -C "$TARGET"
elif [[ "$PAYLOAD" == *.zip ]]; then
  note "payload 是 zip：解包 -> $TARGET"
  command -v unzip >/dev/null || fail "需要 unzip（或用 tar 包）"
  [[ -d "$TARGET" && "$FORCE" == "1" ]] && rm -rf "$TARGET"
  mkdir -p "$TARGET"
  unzip -q "$PAYLOAD" -d "$TARGET"
elif [[ "$PAYLOAD" == *.AppImage ]]; then
  note "payload 是 AppImage：复制 -> $TARGET/deepseek-harness"
  mkdir -p "$TARGET"
  install -m 0755 "$PAYLOAD" "$TARGET/deepseek-harness"
else
  fail "不支持的 payload 类型：$PAYLOAD（支持 目录 / .tar.gz / .tgz / .zip / .AppImage）"
fi

assert_dsh "$TARGET"
[[ -n "$ENV_FILE" ]] && update_env_file "$ENV_FILE" "$DSH_EXE_RESOLVED" "$DSH_CLI_RESOLVED"

note "完成。启动形态（与 dsh/run_task.py 一致）："
note "  ELECTRON_RUN_AS_NODE=1 \\"
note "    '$DSH_EXE_RESOLVED' --expose-internals '$DSH_CLI_RESOLVED' \\"
note "    --profile biz --json --permission-mode workspace-write --approval-policy ask"
