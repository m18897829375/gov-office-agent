from pathlib import Path
p = Path("_wp8_e199/check_readability.py")
s = p.read_text(encoding="utf-8")
old = '''        if not task_id:
            for part in path.stem.split("-"):
                if part.startswith("task-"):
                    task_id = part
                    break'''
new = '''        if not task_id:
            import re

            match = re.search(r"(task-\\d+)", path.name)
            if match:
                task_id = match.group(1)'''
assert old in s
p.write_text(s.replace(old, new), encoding="utf-8", newline="\n")
print("parser fixed")
