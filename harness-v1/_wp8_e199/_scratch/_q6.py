import json, glob, os
for p in sorted(glob.glob("runs/e2e/*/summary.json"), key=os.path.getmtime, reverse=True)[:6]:
    d = json.load(open(p, encoding="utf-8"))
    names = [(a.get("id"), a.get("name"), a.get("ok")) for a in d.get("assertions") or []]
    print(p, "| engine=", d.get("engine"), "| result=", d.get("result"))
    for n in names:
        print("   ", n)
