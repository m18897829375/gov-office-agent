#!/usr/bin/env bash
# cleanup_evalbench.sh —— 清掉评测设施遗留的独立 venv（幂等；不在就报 NOT PRESENT）
#
# 背景：`evalbench` 是评测侧（judge/bench）用的独立 venv，不属于控制面运行时；
# 生产机不该留它（多一份包 = 多一份审计面 + 磁盘）。删目录即彻底移除：
# 它与 /root/gov/venv 无交集，不会碰到已安装的控制面。
set -u
VENV=${1:-/root/autodl-tmp/venvs/evalbench}
LOG=${2:-/root/gov-deploy/wp4/evidence/11-evalbench-cleanup.log}
mkdir -p "$(dirname "$LOG")"
{
  echo "=== evalbench venv 清理 $(date -Iseconds) ==="
  echo "target=$VENV"
  if [ -e "$VENV" ]; then
    echo "found: $(du -sh "$VENV" 2>/dev/null | cut -f1)  $(ls -l "$VENV/bin/python" 2>/dev/null)"
    rm -rf "$VENV" && echo "removed $VENV"
    echo "after: $(ls -d "$VENV" 2>/dev/null || echo gone)"
  else
    echo "NOT PRESENT: $VENV（本机不存在，无需清理）"
    echo "parent dir: $(ls -d "$(dirname "$VENV")" 2>/dev/null || echo '不存在')"
  fi
} 2>&1 | tee "$LOG"
