# WP0 2026-11-30 - 19130 instance
# snapshot: 2026-11-30 19:00:42 +08:00
#
# STATUS: NOT AVAILABLE / NOT RUN
# Reason: /root/miniconda3/envs/vllm still has NO torch/vllm/transformers at snapshot time
#         (site-packages = 22 MB, uv still downloading: 6.7 GB in /root/.cache/uv),
#         so the engine never started and there is no /proc/<pid>/cmdline and no
#         logs/moe_6017.log to read KV pool / kernel routing from.
#
# How to fill this file: see BLOCKED.md section 4 (one installer at a time, then
# ash /root/autodl-tmp/finalize_remote.sh writes versions.txt / cmdline.txt / kernel.txt).
# Nothing in this file is a measurement - no numbers were invented.

`runs/` is intentionally empty: the anchor grid was not run (see evidence/anchors.md).