import hashlib,json,sys
from pathlib import Path
from jsonschema import Draft202012Validator
p=Path(__file__).resolve().parent;repo=p.parents[1]
sys.path.insert(0,str(repo/"harness-v1"));from scenarios.validators import format_structure
schema=Draft202012Validator(json.loads((repo/"harness-v1/scenarios/contracts/S2.schema.json").read_text(encoding="utf8")))
def read(n):return [json.loads(l) for l in n.read_text(encoding="utf-8-sig").splitlines()]
topics="回执整理 展柜编号核查 器材点收 阅览预约核对 挂图保管检查 分类表更新 研讨资料签收 目录凭证登记 留言簿更换 索引卡交还 通行卡盘点 来访登记交接 学习资料装箱 投影幕巡查 报表抄送核实 储物柜盘点 旧目录移交 阅读空间分区 手写稿收存 标牌安装交接 期报目录核对 公共展架交接 电子检索台登记 讲座提纲归集 临时柜盘点 分区上架检查 晚班登记交接 阅览指南登记 展览资料点验 资料领回登记 研习室预定登记 市集材料交还 书刊运输登记 借阅凭证收讫 开架图册点查 到货清单校验 走廊展柜点收 书桌铭牌清点 值勤记录存档 活动资料转交".split()
assert len(topics)==40 and len(set(topics))==40
used={r["input"]["references"][-1]["title"] for r in read(p/"mixed.jsonl")}
docs=[]
for orig in read(repo/"s3-eval/s2-eval-set-v1.2.jsonl"):
 for d in orig["input"]["documents"]:
  if d["title"] in used or d.get("source")!="real_public" or len(d["text"])<1000:continue
  used.add(d["title"]);docs.append((orig["id"],d))
assert len(docs)>=20,len(docs)
for g in range(2):
 rows=[]
 for i in range(20):
  n=g*20+i;t=topics[n];kind=("通知","请示","报告")[i%3];agency="演研县公共资料中心";receiver="各资料组" if kind=="通知" else "演研县办公室"
  ref=f"《{t}业务记录》";deadline=f"2026年12月{6+n%23}日前";phone=f"0000-0066{n+1:04d}"
  fact={"通知":"各资料组核对交接记录并将清单交给接收岗。","请示":"接收岗拟组织各资料组核对交接记录，需办公室批准这一安排。","报告":"接收岗已对交接记录作初核，后续将收集资料组反馈。"}[kind]
  text=f"全合成办公演练。主题：{t}。事项：{fact}办理期限：{deadline}。承办机构：{agency}；收文范围：{receiver}。接收岗虚拟联系方式为{phone}。"
  refs=[{"doc_id":"brief","title":ref,"text":text}];source=None
  if i%2==g:
   source,d=docs[g*10+i//2];refs[0]["text"]+=" 附件为待登记的历史公开目录材料，仅登记其文件名称，不引用其规定作为本任务的办理依据。"
   refs.append({"doc_id":"archive","title":d["title"],"text":d["text"][:8000]})
  subject={"通知":"安排","请示":"组织","报告":"汇报"}[kind]+t+"工作"
  e={"issuing_agency":agency,"main_recipient":receiver,"subject":subject,"basis":[ref],"deadline":deadline,"contact":{"name":"接收岗","phone":phone}}
  inp={"doc_type":kind,"elements":e,"references":refs};schema.validate({"input":inp})
  assert format_structure(f"{agency}关于{subject}的{kind}\n\n{receiver}：\n\n正文。\n\n{agency}\n二〇二六年十二月四日")["ok"]
  rows.append({"case_id":f"ab{g+1}-{i+1:02d}","material_stratum":"independent_mixed_long" if source else "independent_synthetic_short","source_type":"新编合成办公要素；长材料另含历史公开原文，全文按入口8000字截断", "archive_source_case":source,"input":inp})
  path=p/f"independent-{g+1}.jsonl"
 path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf8")
 print(path.name,len(rows),min(sum(len(s["text"]) for s in r["input"]["references"]) for r in rows),max(sum(len(s["text"]) for s in r["input"]["references"]) for r in rows),hashlib.sha256(path.read_bytes()).hexdigest())
