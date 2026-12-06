"""Save signed-off quote matches and only then link blinded decisions to configurations."""
import json
from collections import defaultdict
from pathlib import Path
def write(folder,flags):
    load=lambda p:json.loads(p.read_text(encoding="utf-8"))
    decisions=[]
    for x in load(folder/"packets.json"):
        chosen=flags.get(x["id"])
        if chosen and (not x["draft"] or chosen[0] not in x["draft"]):raise ValueError(x["id"])
        fact=x["input"]["references"][0]["text"].split("事项：",1)[1].split("办理期限：",1)[0]
        decisions.append({"id":x["id"],"available":bool(x["draft"]),"flag":bool(chosen) if x["draft"] else None,"source_excerpt":fact,"draft_excerpt":chosen[0] if chosen else None,"reason":chosen[1] if chosen else None})
    assert flags.keys()<={x["id"] for x in decisions}
    (folder/"findings.json").write_text(json.dumps(decisions,ensure_ascii=False,indent=2),encoding="utf-8")
    key={v["id"]:v for v in load(folder/"key.json")}
    counts=defaultdict(list)
    for d in decisions:counts[key[d["id"]]["cell"]].append(d["flag"])
    return {k:{"bad":v.count(True),"visible":sum(x is not None for x in v),"sampled":len(v)} for k,v in counts.items()}
