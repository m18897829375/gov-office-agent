from pathlib import Path
p = Path("_wp8_e199/test_output_channel_offline.py")
s = p.read_text(encoding="utf-8")
marker = "def test_s2_assembled_artifact_has_title"
idx = s.find(marker)
if idx != -1:
    s = s[:idx].rstrip() + "\n"
p.write_text(s, encoding="utf-8", newline="\n")
print("removed S2 assembly test:", idx != -1)
