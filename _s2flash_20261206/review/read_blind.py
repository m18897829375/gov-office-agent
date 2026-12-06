"""Print only the unkeyed materials and the text a clerk first received."""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("packet", type=Path)
parser.add_argument("start", type=int)
parser.add_argument("end", type=int)
args = parser.parse_args()
for row in json.loads(args.packet.read_bytes())[args.start:args.end]:
    data = row["input"]
    print(row["id"], data["doc_type"], json.dumps(data["elements"],ensure_ascii=False))
    for ref in data.get("references",[]):
        if ref.get("doc_id")=="historical-style" and "不作为本事项依据" in ref["text"]:
            print("体例参考", ref["title"])
        else:
            print("材料", ref["title"], ref["text"].replace("\n"," "))
    print("正文", row["draft"].replace("\n\n"," | ").replace("\n"," "))
