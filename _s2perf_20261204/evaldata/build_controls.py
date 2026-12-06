"""Synthetic office controls; each authored reference is a fact sheet, never a model answer."""
import json
from pathlib import Path
topics=["档案目录核对","借阅登记核对","会议室设备清点","值班簿整理","阅览室开放时段核对","培训场地登记","办公用品库存核对","图书目录更新","会议记录归档","资料室交接"]
rows=[]
for i in range(30):
    kind=("通知","请示","报告")[i%3]
    topic=topics[i//3]
    subject={"通知":"开展","请示":"安排","报告":"报送"}[kind]+topic+"工作"
    agency="演练县资料服务中心"
    recipient="各演练业务组" if kind=="通知" else "演练县办公室"
    deadline=f"2026年12月{10+i%15}日前"
    contact={"name":"演练资料岗","phone":f"0000-0000{i+1:04d}"}
    ref=f"《{topic}任务记录》"
    e={"issuing_agency":agency,"main_recipient":recipient,"subject":subject,"basis":[ref],"deadline":deadline,"contact":contact}
    fact={"通知":"各业务组核对登记内容，并将核对表交资料岗。","请示":"资料岗拟组织业务组核对登记内容，现需请办公室批准此项安排。","报告":"资料岗已完成登记内容的初步核对，下一步将收集业务组反馈。"}[kind]
    evidence=f"合成办公演练记录。主题：{topic}。事项：{fact}办理期限：{deadline}。承办机构：{agency}。收文范围：{recipient}。经办联络：{contact['name']}，{contact['phone']}。"
    rows.append({"case_id":f"synthetic-{i+1:02d}","split":"main" if i<24 else "holdout","source_type":"完全合成，非真实单位、事实或可拨号码；同一事项跨文种相关","material_stratum":"synthetic_complete","input":{"doc_type":kind,"elements":e,"references":[{"doc_id":"ref-1","title":ref,"text":evidence}]}})
base=Path(__file__).resolve().parent
for name,items in [("controls",rows),("controls-main",rows[:24]),("controls-holdout",rows[24:])]:
    (base/(name+".jsonl")).write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in items),encoding="utf-8")
