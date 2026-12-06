#!/bin/bash
REPO="cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit"
echo "=== repo meta: $REPO ==="
curl -s "https://www.modelscope.cn/api/v1/models/$REPO" | head -c 600
echo
echo "=== file list ==="
curl -s "https://www.modelscope.cn/api/v1/models/$REPO/repo/files?Revision=master&Root=" > /tmp/msfiles.json
/root/miniconda3/bin/python3 - <<'PYEOF'
import json
d = json.load(open('/tmp/msfiles.json'))
fs = (d.get('Data') or {}).get('Files') or []
print("N_FILES=", len(fs))
tot = 0
for f in sorted(fs, key=lambda x: -int(x['Size'])):
    print("%13d  %s" % (int(f['Size']), f['Path']))
    tot += int(f['Size'])
print("TOTAL_BYTES", tot, "= %.2f GB" % (tot/1e9))
PYEOF
echo
echo "=== single-connection throughput test (small range) ==="
curl -s -o /dev/null -w 'code=%{http_code} size=%{size_download} speed=%{speed_download} t=%{time_total}\n' \
  --max-time 40 -r 0-33554432 \
  "https://www.modelscope.cn/models/$REPO/resolve/master/model-00001-of-00004.safetensors"
