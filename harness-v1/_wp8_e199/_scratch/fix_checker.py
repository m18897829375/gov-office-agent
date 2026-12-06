from pathlib import Path
p = Path("_wp8_e199/check_readability.py")
s = p.read_text(encoding="utf-8")
s = s.replace('elif scenario == "S2":', 'elif scenario == "S2" or scenario.startswith("S2-"):')
p.write_text(s, encoding="utf-8", newline="\n")
print("checker fixed")
