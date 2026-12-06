from pathlib import Path
p = Path("mcp/business_server.py")
s = p.read_text(encoding="utf-8")
old = '"output": {"type": "object", "description": "结构化模型输出（S1 需要 citations，S3 需要 decisions）"}'
new = ('"output": {\n                "type": ["object", "null"],\n                "description": "结构化模型输出（S1 需要 citations，S3 需要 decisions）",\n            }')
assert s.count(old) == 1, s.count(old)
p.write_text(s.replace(old, new), encoding="utf-8", newline="\n")
print("patched validate schema")
