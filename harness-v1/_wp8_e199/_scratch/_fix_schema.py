from pathlib import Path
p = Path("mcp/business_server.py")
s = p.read_text(encoding="utf-8")
before = s.count("`r`n")
s = s.replace("`r`n", "\n")
p.write_text(s, encoding="utf-8")
print("replaced literal:", before)
# verify blocks
import re
for m in re.finditer(r'"output": \{[^}]*\}', s):
    print(repr(m.group(0)[:160]))
