"""New cache sensitivity prompts. Sources and people are fictional; no repeated old factsheets."""
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator
out=Path(__file__).resolve().parent
schema=json.loads((out.parents[1]/"harness-v1/scenarios/contracts/S2.schema.json").read_text(encoding="utf-8"))
validator=Draft202012Validator(schema)
topics=["夜间阅览服务安排","资料箱标签核对","音像资料交接","旧书修补记录","读者留言整理","阅览区物品认领","征订意见整理","电子阅览席核对","馆藏借出登记","资料夹封面更新","防尘套领用登记","缩微胶卷查验","装订材料登记","阅览室照明巡查","志愿者排班核对","资料上架位置核验","活动展板回收","预约登记复核","阅览卡归还登记","复印材料存档","公共书架标牌核对","讲座宣传页交接","期刊目录录入","投递袋流转核对","记录纸库存盘点"]
locations=["东区","西区","南区","北区","中区","外廊","内廊","前厅","后厅","辅楼"]
aspects=["登记项目的名称","来源批次的标记","保存位置的描述","交接人员的岗位","记录本的封面","页签的完整情况","备用物资的标注","归档目录的顺序","保管箱的标记","资料袋的外观"]
def build(size,offset):
    rows=[]
    for i in range(size):
        n=offset+i;topic=topics[n];kind=("通知","请示","报告")[i%3]
        agency="研习县阅读服务站";receiver="各资料班组" if kind=="通知" else "研习县公共阅读中心"
        title=f"《{topic}工作联系记录》";day=10+n%18;deadline=f"2026年12月{day}日前"
        contact={"name":"研习联络岗","phone":f"0000-0099{n+1:04d}"}
        action={"通知":"各资料班组须核实登记情况，并将核对表交给研习联络岗。","请示":"研习联络岗拟召集资料班组核实登记情况，须由公共阅读中心同意该安排。","报告":"研习联络岗已核实登记情况，计划收集资料班组的书面反馈。"}[kind]
        fact=f"完全合成的办公演练事实单。主题：{topic}。事项：{action}办理期限：{deadline}。发文机关：{agency}。收文范围：{receiver}。联系岗位为研习联络岗，虚构号码为{contact['phone']}。"
        refs=[{"doc_id":"record","title":title,"text":fact}]
        if i%2==0:
            lines=[f"完全合成的资料目录摘记：{topic}。此表只供了解登记字段的命名，各行均为阅览服务站内部练习记录。此次任务的收发机关、事项和时限均以工作联系记录为准。"]
            for j in range(30 + (n*7)%45):
                place=locations[(j+n)%10];aspect=aspects[(j//10+n)%10]
                lines.append(f"登记摘记第{j+1}项：{topic}，{place}资料架。目录备注写明{aspect}，保管卡列在对应资料夹内；本条作为查找该项记录时的索引。")
            refs.append({"doc_id":f"catalogue-{n+1}","title":f"{topic}内部登记摘记","text":"\n".join(lines)})
        subject={"通知":"办理","请示":"组织","报告":"说明"}[kind]+topic+"工作"
        inp={"doc_type":kind,"elements":{"issuing_agency":agency,"main_recipient":receiver,"subject":subject,"basis":[title],"deadline":deadline,"contact":contact},"references":refs}
        validator.validate({"input":inp})
        rows.append({"case_id":f"cache-{size}-{i+1:02d}","source_type":"纯合成、首次构造，机关、岗位、目录及联系方式均为虚构","material_stratum":"cache_long" if i%2==0 else "cache_short","input":inp})
    (out/f"cache-{size}.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf8")
    return rows
allrows=build(5,0)+build(20,5)
assert len({json.dumps(r["input"],ensure_ascii=False,sort_keys=True) for r in allrows})==25
for n in (5,20):
    subset=[r for r in allrows if r["case_id"].startswith(f"cache-{n}-")]
    lens=[sum(len(x["text"]) for x in r["input"]["references"]) for r in subset]
    print(n,"short/long",sum(t<1000 for t in lens),sum(t>=1000 for t in lens),"range",min(lens),max(lens),"sha",hashlib.sha256((out/f"cache-{n}.jsonl").read_bytes()).hexdigest())
