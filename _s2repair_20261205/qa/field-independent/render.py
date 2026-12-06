import json,sys,collections
from pathlib import Path
from summarize import summarize
here=Path(__file__).resolve().parent
fmt=lambda v:"未达" if v is None else f"{v:.2f}"
def cell(metric):
 return f'{metric["visible"]} · {fmt(metric["all_p50"])}/{fmt(metric["all_p95"])}'
def render(snap):
 summary=json.loads((snap/"summary.json").read_text(encoding="utf8"));ledger=[json.loads(l) for l in (snap/"ledger.jsonl").read_text(encoding="utf8").splitlines()]
 rows={};by_wave={}
 for r in ledger:
  case=Path(r["path"]);wave=case.parent;key=case.parents[1].name
  if not (wave/"end.json").exists() or r.get("submitted_ms") is None:continue
  rows.setdefault(key,[]).append(r);by_wave.setdefault((key,wave.name.rsplit("-",2)[1]),[]).append(r)
 def line(key,rr,label,first_round=False):
  s=summarize(rr)[key]; codes=collections.Counter(str(r.get("http")) for r in rr);j=summary.get("journal",{}).get(key,{})
  if first_round:j=json.loads((here/"first-round-journals.json").read_text(encoding="utf8")).get(key,{})
  return "| "+" | ".join([label,str(s["n"]),"/".join(str(codes.get(k,0)) for k in ["201","200","502","504","None"]),cell(s["http"]),cell(s["http_draft"]),cell(s["body"]),cell(s["editable"]),cell(s["ready"]),cell(s["backend"]),str(s["first_display_r1"]),str(j.get("mismatched_positions","待结算"))])+" |"
 heading=["| 测试组 | 已提交 | HTTP 201/200/502/504/未观测 | HTTP返回 | HTTP有稿 | 首屏正文 | 前台可编辑 | 前台可送审 | 后台可送审 | 默认r1 | journal错位 |","|---|---:|---|---|---|---|---|---|---|---:|---:|"]
 out=["### E{ID}：真实工作台当日已完成轮次与现场截止进度（2026-12-05）","","表中单元格为观测份数及全提交分母P50/P95秒，从浏览器首次点击起计，最近秩；缺失排在观测值之后，超过成功覆盖的秩记未达。已完成波次进入统计，未发和中断位置另列。可编辑与可送审由当时本人可见的编辑框或可送审按钮/同版审核单观测。后台须将同一业务任务版本、原生DSH会话、写回执、磁盘稿和业务库摘要对上。HTTP返回时间包含错误响应。","",f"冻结计划1080次。{summary['inventory']}。","", "A/A为同题重复校准，主比较仅使用完整对齐的轮次。",*heading]
 for k,v in rows.items():
  if k.startswith("aa-"):out.append(line(k,v,k))
 for n in [5,20]:
  keys=[f"main-{v}-{n}" for v in "ABCD"];rounds=[t for t in "0123" if all(len(by_wave.get((k,t),[]))==20 for k in keys)]
  for t in rounds:
   sets=[]
   for k in keys:
    values=by_wave[(k,t)];sets.append(sorted((v["case_id"],json.dumps(json.loads((Path(v["path"])/"input.json").read_text(encoding="utf8")),ensure_ascii=False,sort_keys=True)) for v in values))
   assert all(v==sets[0] for v in sets),"Unequal paired inputs"
   for k in keys:out.append(line(k,by_wave[(k,t)],f"{k} 轮{int(t)+1}",first_round=t=="0"))
 out.extend(["","**首轮解释**　5路与20路各有4个版本、每个20份，首次完全配对共160次。A/A另80次。5路在A、B、C、D的四个独立工作台分别有2、0、0、0个日志文件和数据库位置不一致；20路首次完整轮次均为0。比较的是当时各库快照，详情见first-round-journals.json，不用随后续轮次混写的末态覆盖。各组送审P95均未达；不能仅凭中位数判定业务可用。5路A/A在两轮都观察到前台可送审的14件中，同题两次耗时绝对差的中位数为10.40秒。前台可编辑与可送审可能同时出现，不能把计数直接相加。",
 "","**盲查与归因**　每个负载同轮、同版本按冻结的题目哈希每文种抽2题，每版6个位置，共48个位置。5路各版都取得6稿，发现实质问题A2、B2、C2、D4。20路各版实际取得A5、B4、C6、D5稿，其中有实质问题A1、B3、C2、D3。5路D三份在模型原生工具首写r1中就已加入材料外事项；另一份报告在r1/r2文本有期限，到r3的工具实参才遗漏，装配稿及首次屏显均沿用r3。该轮D还有5份有据通知将‘登记结果交资料岗’写为‘登记结果报送至演练资料岗’，被拦为新增报送义务，其中3份首屏已到r24。20路D抽中有问题的三份均在原生r1已出现。本轮不能证明D提升材料忠实度，人工修改率及审批轮数未测。",
 "","**异常回显与诊断**　正式首轮C、D成功响应均为正常committed，未观测到同次interrupted恢复交付，不以C普通201或事后回读充作该功能的真实成功例。首轮前另有一次5请求观测器/路由异常诊断（4个客户端响应正文未捕获、1个502，未使用正式Pacer路由）及1件修正后的金丝雀（HTTP 24.535秒、默认r2可送审24.813秒）。两者单列于正式分母之外。",
 "","截至快照各版完成区块（含尚未凑齐四版的区块，不能逐行跨版比较）。",*heading])
 for k,v in sorted(rows.items()):
  if not k.startswith("aa-"):out.append(line(k,v,k))
 extra=[]
 for n in (5,20):
  for t in ("1","2","3"):
   complete=[(k,v) for (k,rr),v in by_wave.items() if rr==t and k.startswith("main-") and k.endswith("-"+str(n)) and len(v)==20]
   if 0<len(complete)<4:
    sets=[sorted((v["case_id"],json.dumps(json.loads((Path(v["path"])/"input.json").read_text(encoding="utf8")),ensure_ascii=False,sort_keys=True)) for v in rr) for k,rr in complete]
    assert all(s==sets[0] for s in sets)
    extra.extend(line(k,rr,f"{k} 轮{int(t)+1}（局部）") for k,rr in complete)
 if extra:out.extend(["","其余已完成的单轮区块，仅表内同轮同档之间题目对应，缺少的版本不填补。",*heading,*extra])
 (snap/"cutoff-draft.md").write_text("\n".join(out)+"\n",encoding="utf8")
if __name__=="__main__":render(Path(sys.argv[1]))
