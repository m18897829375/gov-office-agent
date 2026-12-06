#!/usr/bin/env bash
# T14 远端环境：venv + temporal CLI（gh-proxy range 并发下载）
set -euo pipefail
BASE=/root/autodl-tmp/harness-k-durable
mkdir -p "$BASE/bin" "$BASE/logs"

echo "[1] venv"
if [ ! -x "$BASE/.venv/bin/python" ]; then
  /root/miniconda3/bin/python -m venv "$BASE/.venv"
fi
"$BASE/.venv/bin/python" -V

echo "[2] pip deps"
"$BASE/.venv/bin/pip" install -q --disable-pip-version-check temporalio sqlalchemy==2.0.48 PyYAML==6.0.3 jsonschema==4.25.1 2>&1 | tail -3
"$BASE/.venv/bin/python" -c "import temporalio, sqlalchemy, yaml; print('temporalio', temporalio.__version__)"

echo "[3] resolve temporal CLI asset"
META=$BASE/logs/temporal_release.json
curl -sS --max-time 30 -H 'Accept: application/vnd.github+json' \
  https://api.github.com/repos/temporalio/cli/releases/latest -o "$META"
python3_bin="$BASE/.venv/bin/python"
"$python3_bin" - "$META" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))
print("tag:", d.get("tag_name"))
for a in d.get("assets", []):
    n=a["name"]
    if "linux_amd64" in n and n.endswith(".tar.gz") and "sbom" not in n:
        print("asset:", n, a["size"], a["browser_download_url"])
PY

URL=$("$python3_bin" - "$META" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))
for a in d.get("assets", []):
    n=a["name"]
    if "linux_amd64" in n and n.endswith(".tar.gz") and "sbom" not in n:
        print(a["browser_download_url"]); break
PY
)
SIZE=$("$python3_bin" - "$META" <<'PY'
import json,sys
d=json.load(open(sys.argv[1]))
for a in d.get("assets", []):
    n=a["name"]
    if "linux_amd64" in n and n.endswith(".tar.gz") and "sbom" not in n:
        print(a["size"]); break
PY
)
TAG=$("$python3_bin" -c "import json,sys;print(json.load(open(sys.argv[1]))['tag_name'])" "$META")
echo "url=$URL size=$SIZE tag=$TAG"

OUT=$BASE/bin/temporal_cli.tar.gz
if [ ! -s "$OUT" ]; then
  echo "[4] range download via gh-proxy (8 chunks)"
  PROXY="https://gh-proxy.com/${URL}"
  N=8
  CH=$(( (SIZE + N - 1) / N ))
  for i in $(seq 0 $((N-1))); do
    S=$(( i * CH )); E=$(( S + CH - 1 )); [ $E -ge $SIZE ] && E=$((SIZE-1))
    ( curl -sS --max-time 600 -r "$S-$E" -o "$OUT.part$i" "$PROXY" && echo "chunk $i ok" ) &
  done
  wait
  cat $(for i in $(seq 0 $((N-1))); do echo "$OUT.part$i"; done) > "$OUT"
  rm -f "$OUT".part*
fi
ls -l "$OUT"
sha256sum "$OUT"

echo "[5] extract"
tar -xzf "$OUT" -C "$BASE/bin"
chmod +x "$BASE/bin/temporal"
"$BASE/bin/temporal" --version
echo "[done]"
