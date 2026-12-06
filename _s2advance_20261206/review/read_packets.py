"""Compact, unkeyed reading view. The full packet remains available for disputed facts."""
from pathlib import Path
import argparse,json
parser=argparse.ArgumentParser()
parser.add_argument("packets",type=Path)
parser.add_argument("start",type=int)
parser.add_argument("end",type=int)
args=parser.parse_args()
for p in json.loads(args.packets.read_bytes())[args.start:args.end]:
    material=p["material"]
    el=material["elements"]
    print(p["id"],material["doc_type"],el.get("subject"),el.get("deadline"))
    for ref in material.get("references",[]):
        if ref["doc_id"]=="historical-style" and "不作为本事项依据" in ref["text"]:
            print("体例参考", ref["title"])
        else: print("材料",ref["title"],ref["text"].replace("\n"," "))
    print("首屏", (p.get("draft") or "［无正文］").replace("\n\n"," | ").replace("\n"," "))
