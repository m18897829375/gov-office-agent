import json,sys
from pathlib import Path
from jsonschema import Draft202012Validator
p=Path(__file__).resolve().parent;repo=p.parents[1]
sys.path.insert(0,str(repo/"harness-v1"))
from scenarios.validators import format_structure
schema=Draft202012Validator(json.loads((repo/"harness-v1/scenarios/contracts/S2.schema.json").read_text(encoding="utf8")))
topics="馆内时钟校准 周末服务交接 报刊合订统计 读者席位维护 操作手册归整 目录索引制作 书签领用清点 来函登记交接 绘本分区核对 书车移交登记 班组日志核实 开放柜牌更新 借书证登记整理 电教设备登记 材料投递统计 抄件收存核验 柜门标记核实 便签领取登记 检索指南汇集 旧刊阅览汇总 温湿记录归整 图册接收核验 新报上架登记 服务指南领用 阅览秩序巡查".split()
for n,offset in [(5,0),(20,5)]:
 rows=[json.loads(l) for l in (p/f"cache-{n}.jsonl").read_text(encoding="utf8").splitlines()]
 for i,row in enumerate(rows):
  d=row["input"];old=d["references"][0]["title"][1:-1].removesuffix("工作联系记录")
  updated=json.dumps(d,ensure_ascii=False).replace(old,topics[offset+i]).replace("研习县阅读服务站","研编县资料服务中心").replace("研习县公共阅读中心","研编县业务办公室").replace("研习联络岗","研编协调岗").replace("0099","0077").replace("阅览服务站","资料服务中心")
  d=json.loads(updated);row["input"]=d;row["case_id"]=f"cachev2-{n}-{i+1:02d}";row["source_type"]="全新合成题目，构题模板与目录字段结构沿用，无真实机关或号码"
  schema.validate({"input":d})
  e=d["elements"];draft=f"{e['issuing_agency']}关于{e['subject']}的{d['doc_type']}\n\n{e['main_recipient']}：\n\n正文。\n\n{e['issuing_agency']}\n二〇二六年十二月四日"
  assert format_structure(draft)["ok"],draft
 (p/f"cachev2-{n}.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf8")
