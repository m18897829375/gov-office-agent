"""Submit each public office task once and retain the full client and server evidence."""
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:3186"
CASES = OUT / "cases"
CASES.mkdir(exist_ok=True)
def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")

def prepare():
    items = []
    hotline = ("社保卡有什么用？怎么用？", "https://app.www.gov.cn/govdata/gov/202108/13/474654/article.html", "社保卡临时挂失可通过社保卡服务网点、12333电话服务热线、网上服务平台或服务银行客服平台办理。")
    shared = "https://app.www.gov.cn/govdata/gov/202111/18/478321/article.html"
    sources = [
        ("做好社会保障卡临时挂失告知", *hotline),
        ("做好企业职工养老保险跨省转移网上申请指引", "养老保险关系转移办事指南", "https://12333.gov.cn/portal/common/bszn/gxzy?pfaId=202105281700000002", "城镇企业职工养老保险关系跨省转移可在线申请，也可通过掌上12333及电子社保卡渠道查询审核结果和转移进度。"),
        ("做好养老保险待遇资格认证服务引导", "国家社会保险公共服务平台，你会用吗？", shared, "参保人可以通过国家社会保险公共服务平台办理养老保险待遇资格认证。"),
        ("做好失业保险待遇网上申领指引", "人社热点问题解答", "https://rsj.huangshi.gov.cn/xxgk/zc/zcjd/202506/t20250609_1229015.html", "参保人员可在微信或支付宝搜索电子社保卡小程序，通过首页的失业保险待遇申领服务提交申请。"),
        ("做好社会保障卡卡面信息核对提醒", "人社热点问题解答", "https://rsj.huangshi.gov.cn/xxgk/zc/zcjd/202506/t20250609_1229015.html", "领卡时核对姓名、社会保障号码和照片。有误请联系发卡单位，可咨询当地社保卡服务网点或12333服务热线。"),
        ("做好参保群众个人权益记录查询引导", "国家社会保险公共服务平台，你会用吗？", shared, "国家社会保险公共服务平台提供个人社保权益记录查询服务。"),
        ("做好社保卡应用状态查询指引", "阿图什市人民政府公开办事材料", "https://www.xjats.gov.cn/xjats/c112139/202407/12e046a0653f4aaf9d1e66b3830cb347.shtml", "社保卡应用状态可以通过电子社保卡、国家社会保险公共服务平台、12333电话或社保卡服务机构网点查询。"),
    ]
    for n,(subject,title,url,summary) in enumerate(sources,1):
        facts=[(title,url,summary)]
        # This general service contact is separately sourced. Never infer a staff name.
        recipient="各社保服务窗口"
        if n not in (1,5,7):
            # Single purpose: consultation/questions about this hotline itself.
            # Do not repurpose a card-loss number for pensions or benefit decisions.
            contact=None
        else:
            contact={"name":"人社服务热线","phone":"12333"}
        elements={"issuing_agency":"演练县人力资源和社会保障局","main_recipient":recipient,"subject":subject,"basis":[title]}
        if contact:
            elements["contact"]=contact
        refs=[{"doc_id":"ref-1","title":title,"text":summary}]
        items.append((f"new-{n:02}",{"cohort":"new","source_type":"公开办事资料摘要，新设练习发文任务及收发机关；无目标通知正文","sources":facts},
                      {"doc_type":"通知","elements":elements,"references":refs}))
    dataset=OUT.parents[2]/"s3-eval"/"s2-eval-set-v1.2.jsonl"
    for line in dataset.read_text(encoding="utf-8-sig").splitlines():
        row=json.loads(line)
        if row["sub_scenario"]!="通知": continue
        ctx=row["input"]["context"]
        refs=[{k:d[k] for k in ("doc_id","title","text")} for d in row["input"]["documents"]]
        for ref in refs: ref["text"]=ref["text"][:8000]
        title=row["provenance"]["title"]
        agency=re.search(r"发文机关：(.*)",ctx).group(1)
        recipient=re.search(r"主送(?:范围|机关)：(.*)",ctx).group(1)
        subject=title.removeprefix(agency).removeprefix("关于").removesuffix("通知").removesuffix("的").removesuffix("的紧急")
        refs.append({"doc_id":"brief","title":"原始起草任务单","text":ctx})
        items.append((row["id"],{"cohort":"historical","source_type":"历史目标回顾构题；原样本无联系人","target_url":row["provenance"]["url"],"source_dataset":str(dataset),"source_lengths":[len(x["text"]) for x in row["input"]["documents"]],"original_refs":row["input"]["documents"]},
                    {"doc_type":"通知","elements":{"issuing_agency":agency,"main_recipient":recipient,"subject":subject,"basis":[d["title"] for d in refs if d["doc_id"]!="brief"]},"references":refs}))
    for name,metadata,data in items:
        directory=CASES/name
        directory.mkdir(exist_ok=True)
        if not (directory/"input.json").exists():
            save(directory/"input.json",data);save(directory/"sources.json",metadata)
    return items

def run(name):
    folder=CASES/name
    if (folder/"result.json").exists(): return
    with httpx.Client(base_url=BASE,timeout=380,headers={"Authorization":"Bearer clerk-key"}) as client:
        meta=client.get("/v1/scenarios/meta").json()
        assert meta["engine"]["mock"] is False and meta["engine"]["kind"]=="dsh"
        save(OUT/"engine.json",meta["engine"])
        start=dt.datetime.now(dt.timezone.utc).isoformat()
        timer=time.monotonic()
        result={"case":name,"start":start,"attempts":1,"channel":"workbench HTTP","browser_click":False}
        save(folder/"started.json",result)
        try:
            r=client.post("/v1/scenarios/tasks",headers={"Idempotency-Key":"notice-run01-"+name},json={"scenario":"S2","input":json.loads((folder/"input.json").read_text(encoding="utf-8")),"submit":True,"assemble":True})
            result.update(http=r.status_code,body=r.json(),post_s=time.monotonic()-timer)
            task=r.json().get("task_id") or (r.json().get("task") or {}).get("task_id")
            if task:
                for suffix,target in [("","detail"),("/sessions","sessions")]:
                    resp=client.get("/v1/scenarios/tasks/"+task+suffix)
                    save(folder/(target+".json"),resp.json())
        except Exception as exc:
            result["error"]=str(exc)
        result["wall_s"]=time.monotonic()-timer
        save(folder/"result.json",result)
        print(name,result.get("http"),round(result["wall_s"],2),flush=True)

if __name__=="__main__":
    items=prepare()
    for name,meta,data in items:
        if sys.argv[1]=="prepare": break
        if sys.argv[1]=="all" or name in sys.argv[1:]: run(name)

