"""Predeclared high-specificity source fidelity checks for authored control facts only."""
import json
import re
from pathlib import Path
root=Path(__file__).resolve().parent
runner=root.parent/"runner"
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def scan(draft,req):
    kind=req["doc_type"]
    fact=req["references"][0]["text"].split("事项：",1)[1].split("办理期限：",1)[0]
    tests=[]
    if kind=="报告":
        tests.append(("报告混用请示结语",r"(?:妥否|当否|以上请示)[，,、\s]*请[予以]*批[示复]"))
    if kind in ("报告","请示"):
        tests.append(("增加材料未规定的报送对象或义务",r"[^。\n]{0,72}(?:报送至|报送给|报[送]?至|上报至)(?:演研县(?:公共资料中心|办公室)|演练县(?:资料服务中心|办公室)|办公室|资料服务中心)[^。\n]{0,20}"))
    if kind=="通知":
        tests.append(("扩大适用范围",r"(?:全县范围内|全县所有|全县各单位|全县各部门)"))
        tests.append(("新增逾期认定",r"逾期[^。\n]{0,20}(?:不予受理|视为未完成|视为放弃)"))
    out=[]
    for rule,regex in tests:
        match=re.search(regex,draft)
        if match and match[0] not in fact:
            out.append({"rule":rule,"draft_excerpt":match[0],"source_excerpt":fact})
    return out
def main():
    checked=[]
    for report in sorted((root/"audited").glob("*.json")):
        cell=load(report)
        manifest=runner/(cell["cell"]+".manifest.json")
        meta=load(manifest) if manifest.is_file() else {}
        runtime=runner/(meta.get("runtime","runtime") if isinstance(meta,dict) else "runtime")
        for o in cell["outcomes"]:
            if not o["case_id"].startswith(("mixed-","synthetic-","ab1-","ab2-")):continue
            entry={"cell":cell["cell"],"case":o["case_id"],"request_id":o["request_id"],"evidence":o["evidence"],"program_visible":o["qualified"],"flags":[]}
            if o["qualified"]:
                p=root.parent/o["evidence"]
                detail=load(p/"detail.json")
                rv=next(r for r in detail["revisions"] if r["revision"]==o["revision"])
                draft=(runtime/rv["artifact_path"]).read_text(encoding="utf-8-sig");req=load(p/"request.json")["input"]
                entry.update(revision=rv["revision"],artifact_sha256=o["artifact_sha256"],flags=scan(draft,req))
            checked.append(entry)
    (root/"source-fidelity-screen.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in checked),encoding="utf-8")
    print(len(checked),"rows",sum(bool(r["flags"]) for r in checked),"with at least one flag")
if __name__=="__main__":main()

