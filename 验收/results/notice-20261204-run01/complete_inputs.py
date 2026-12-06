from replay import OUT, save
import json

dest=OUT.parent/"notice-20261204-complete01"/"cases"
dest.mkdir(exist_ok=True)
for idx,(original,keyword,deadline,action) in enumerate([
    ("new-01","大家可以通过","2026年12月10日前","在窗口张贴临时挂失渠道说明"),
    ("new-03","点击“待遇资格认证”","2026年12月15日前","在窗口更新认证操作指引"),
    ("new-07","社保卡应用状态：","2026年12月18日前","在窗口展示社保卡应用状态查询渠道"),
],1):
    folder=dest/f"complete-{idx:02}"
    folder.mkdir(exist_ok=True)
    old=json.loads((OUT/"cases"/original/"input.json").read_text(encoding="utf8"))
    source=next(json.loads(p.read_text(encoding="utf8")) for p in (OUT/"public-sources").glob("*.json") if original in json.loads(p.read_text(encoding="utf8"))["cases"])
    excerpt=next(p for p in source["passages"] if keyword in p)
    title="窗口服务演练任务单"
    contact={"name":"演练联络岗","phone":f"内线80{idx}"}
    el={**old["elements"],"contact":contact,"deadline":deadline,"basis":[title]}
    facts=f"起草用途：虚构县的内部窗口服务演练。按《{title}》要求，请于{deadline}{action}。不要求报送，不设考核、处罚或其他日期。内部演练联系人：{contact['name']}；联系电话：{contact['phone']}。"
    data={"doc_type":"通知","elements":el,"references":[{"doc_id":"ref-001","title":title,"text":facts+"\n公开办事材料《"+source["title"]+"》原文摘录：\n"+excerpt}]}
    save(folder/"input.json",data)
    save(folder/"sources.json",{"cohort":"supplement_complete","paired_case":original,"public_url":source["url"],"html_sha256":source["sha256"],"verbatim_excerpt":excerpt,"exercise_brief":facts,"limitations":"县名、起草任务、内部电话、工作期限由编题者给定，公开依据是办事资料，不代表真实发文。"})

