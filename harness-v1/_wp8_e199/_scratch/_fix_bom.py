from pathlib import Path
p = Path("mcp/business_server.py")
s = p.read_text(encoding="utf-8")
s = s.lstrip("\ufeff")
p.write_text(s, encoding="utf-8", newline="\n")
print("starts with:", repr(s[:40]))
