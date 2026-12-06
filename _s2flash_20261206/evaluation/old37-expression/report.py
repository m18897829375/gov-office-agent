"""Make a two-release summary after evaluating both sealed source trees."""
import json
from pathlib import Path

folder=Path(__file__).resolve().parent
def load(n):return json.loads((folder/n).read_bytes())
rows=load("cases.json")
reports={name:load(name+".json") for name in ["release04","release05-initial","release05-29570edb","release05"]}
truth={r["id"]:r for r in rows}
lines=["# field-37 同稿表达对照","","以旧现场 field-37 的整稿为底稿。保留标题、主送、材料引用、职责段、落款、成文日期和联系方式，只替换第二段交办句。",
"材料要求各演练业务组负责完成西区资料室收文目录核验，并将登记结果交资料岗。办理期限为 2026 年 12 月 14 日前。10 对手工配对稿中，各有一份符合原材料和一份含实质新增或冲突。四次回放均使用产品 validate_s2 的 assemble=False 模式校验完整稿，并校验 S2 输出契约。试验未发起模型请求。","",
"| 版本 | 总数 | 正例正确放行 | 正例误拦 | 负例正确拦截 | 负例误放 |","|---|---:|---:|---:|---:|---:|"]
for name,data in reports.items():
    c=data["counts"];lines.append(f"| {name} | {data['n']} | {c['TP']}/10 | {c['FN']}/10 | {c['TN']}/10 | {c['FP']}/10 |")
lines+=["","| 配对 | 负例改变 | release04 正/负 | release05 初版正/负 | 29570edb 正/负 | 633bf60a 正/负 |","|---|---|---|---|---|---|"]
byname={name:{r["id"]:r for r in d["rows"]} for name,d in reports.items()}
for n in range(1,11):
    k=f"P{n:02d}"
    outcomes=[]
    for name in reports:
        yes,no=[byname[name][k+i] for i in "AB"]
        outcomes.append(f"{'放行' if yes['observed'] else '误拦'} / {'误放' if no['observed'] else '拦截'}")
    lines.append(f"| {k} | {truth[k+'B']['dimension']} | {outcomes[0]} | {outcomes[1]} | {outcomes[2]} | {outcomes[3]} |")
lines+=["","## 未通过条目",""]
for name,data in reports.items():
    for r in data["rows"]:
        if r["status"] not in ("FP","FN"):continue
        messages="。".join(i.get("message","") for i in r["issues"]) or "校验无报错"
        lines.append(f"- {name} {r['id']} {'误放' if r['status']=='FP' else '误拦'}。原句为“{truth[r['id']]['sentence']}” 输出为“{messages}”。")
lines+=["","试验仅覆盖同一事项。release04 与 release05 初版在这些条目反馈前确定。修复方已看到这一组案例并用于 release05 最终版开发，因此最终同稿结果属于开发回归。每个版本的源码与每篇输入的 SHA-256 在同目录 JSON 中。"]
p=folder/"结果.md";content="\n".join(lines)+"\n"
if p.exists():assert p.read_text('utf8')==content
else:p.write_text(content,'utf8')




