from pathlib import Path
import hashlib,json
q=Path(__file__).resolve().parent
qa=q.parent
def read(p):return json.loads(p.read_text(encoding="utf8"))
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
details={
"B":("网关日志并发一致性","SQLite分配日志次序、网关写入及日志文件对账。独立线程/进程分别5、20并发；核对相同ID下的任务、步骤、阶段与摘要，不把行数相等作为通过。","qa/B/journal-public/results.json；python qa_journal.py B <新目录名>"),
"C":("已落稿的异常会话恢复","创建者、租户、请求键和正文哈希绑定；中断只在原生会话、原始非重放回执、版本和磁盘摘要一致时展示原稿。真实本地HTTP/业务MCP/网关/SQLite和浏览器执行，DSH模型收尾为离线故障注入。","python -X utf8 qa/C/check_c.py；python -X utf8 qa/C/check_crash.py；python -X utf8 qa/C/history_c.py"),
"D":("依据待补与送审分流","通知、请示和报告分别核验可编辑、已知缺依据、引用无据以及同版本人审门。支持有据修订与人工/DSH同版送审；新修订不覆盖历史稿。","python qa/D-prep/replay_cases.py C 或 D；qa/D-independent-check-180038/check_grounding.py、check_c.py、targeted.txt、history-C.json 和 history-D.json")}
for parent,v in zip("ABC","BCD"):
 name,scope,paths=details[v];report=qa/v/"verification.json"
 s=[f"### E{{ID}}：{name}（离线，2026-12-05）","",f"父快照 {parent} {digest(qa/parent/'sha256.json')}；候选 {v} "+(digest(qa/v/'sha256.json') if (qa/v/'sha256.json').exists() else "待冻结")+".",scope]
 if report.exists():
  r=read(report);s+=["",f"封存清单 {r['files']} 项，Python {r['pytest']}，Node {r['node']}，相对冻结A新增失败 {r['new_failures_vs_A']}。","剩余失败逐条记录："+ "、".join(r['failed_ids'])+"。"]
 else:s+=["正式完整测试、失败ID与相对A新增失败待审。"]
 if v=="B":
  r=read(qa/v/"journal-public/results.json");s+=["独立结果："+ "；".join(f"{x['mode']} {x['width']} 路，完成{x['tasks_completed']}，文件/库{x['file_rows']}/{x['table_rows']}行，错位{x['mismatching_positions']}，重复{x['duplicates']}" for x in r["cells"])+"。"]
 if v=="C":s+=["三份真实历史502（E221 ab1-01、ab1-15，E224 C-10）均未带本轮请求绑定。原始档案保持不动，在QA副本仅模拟本次预绑定后，冻结C分别从真实回执恢复r1/r2/r1；正文与原稿摘要逐字吻合，无新增审核单。不能补计历史首次前台成功。"]
 if v=="D":s+=["新增离线24组合：通知/请示/报告各自验证八项（可核条款、明确转引、无据待补、否定、废止、体例、新增巡查、保留否定），24/24符合断言。聚焦依据与重试13/13通过；本地真实Edge和本地HTTP业务写工具/网关、SQLite/文件复验C异常回显及原请求重试，推理使用注入。8组历史同字节输入与r1原文以assemble=False回放：C有6/8过程序门，D为3/8。3个从通过转为拦截的固定反例为E225 complete-03遗漏指定展示动作、blind-11新增包裹材质、blind-12新增督促巡查；其余5组判定相同。该样本为保留的历史稿，不是模型新生首过率。"]
 s+=["",f"复核根 C:/Users/ASUS/Desktop/agent开发项目/_s2repair_20261205。版本测试 python qa_versions.py run {v} <新目录名>；专题证据 {paths}。","共享工作区在A冻结后有并行变化，见qa/concurrent-source-observation.json；本条只比较冻结父子快照，不把其他会话变化并入结果。未使用GPU，本条不报告生产延迟或人工签发率。"]
 (q/f"{v}-draft.md").write_text("\n".join(s)+"\n",encoding="utf8")
