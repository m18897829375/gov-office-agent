"""Generate the field tables from the lead's checks and the signed-wave verifications."""
from pathlib import Path
from collections import Counter
import json

REVIEW=Path(__file__).resolve().parent
FIELD=REVIEW.parent/"field/live"
def read(p):return json.loads(p.read_bytes())
def q(v):return "未达" if v is None else f"{v:.2f}"
def pair(d):return f"{q(d['all_p50'])} / {q(d['all_p95'])}"
def cmp(v,x):
    return v is None and x is None or v is not None and x is not None and abs(v-x)<.002

def build():
    checked=read(REVIEW/"field-verified.json")
    blind=read(REVIEW/"field-quality.json")["rows"]
    output=["# 单因素交办校验现场对照","",
       "基线为 D-debug4，候选为交办校验第二版。A/B、B/A 分别为两档的运行次序。每份经真实浏览器提交，连接同一自适应 Pacer、原生办公 DSH 和 GPU 模型。时间取浏览器点击到同版目标首次出现的最近秩，未出现排末。正文已加载沿用 E233 的控件及同版正文核对，实质正文可见另以 1280×720 未滚动视口、段落字框和遮挡命中计数。","",
       "| 并发/版本 | 材料 | 提交 | 实质正文首屏可见 | 同版正文加载 | 可编辑 | 可送审 | ≤180秒可送审 | 首屏r1 | HTTP 201/502/504 |",
       "|---|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    stats=[];quality=[];explain=[]
    for group in checked["groups"]:
        n=group["load"]; label=group["label"]; st=group["stratum"]
        wave=next(FIELD.glob(f"*-{label}-{n}"))
        a=read(wave/"summary.json")[st]
        for key in ("body","editable","ready"):
            assert a[key]["n"]==group[key]["n"] and all(cmp(a[key][x],group[key][x]) for x in ("all_p50","all_p95"))
        rows=[x for x in blind if x["wave"]==wave.name and (st=="all" or x["sufficient"]==(st=="sufficient"))]
        assert len(rows)==a["n"]
        l=f"{n}路{'基线' if label=='baseline' else '候选'}"
        s={"all":"全部","sufficient":"充分","insufficient":"不足"}[st]
        h=a["http"]
        output.append(f"| {l} | {s} | {a['n']} | {a['initial_visible']} | {a['body']['n']} | {a['editable']['n']} | {a['ready']['n']} | {a['ready']['le180']} | {a['r1']} | {h.get('201',0)}/{h.get('502',0)}/{h.get('504',0)} |")
        stats.append(f"| {l} | {s} | {pair(a['visible'])} | {pair(a['body'])} | {pair(a['editable'])} | {pair(a['ready'])} |")
        v=Counter(x["verdict"] for x in rows)
        true_ready=sum(x["ready"] and x["decision"]=="supported" for x in rows)
        pending=sum(x["same_pending"] for x in rows)
        counts=Counter(r["decision"] for r in rows)
        quality.append(f"| {l} | {s} | {len(rows)} | {pending} | {true_ready} | {v['false_release']} | {v['supported_with_validation_issues']} | {v['supported_not_delivered_for_review']} | {counts['uncertain']} | {v['no_body']} |")
        if st=="all":
            explain.append(f"| {l} | {a['sessions']} | {a['steps']} | {a['write_attempts']} | {a['distinct_bodies']} | {a['directed_revisions']} | {a['eligible_recovered']} | {a['zero_write_failures']} |")
    output+=["","## 全提交分位数","",
       "| 并发/版本 | 材料 | 实质正文可见 P50/P95 秒 | 正文加载 P50/P95 秒 | 可编辑 P50/P95 秒 | 可送审 P50/P95 秒 |",
       "|---|---|---:|---:|---:|---:|",*stats,"",
       "各波 summary.json 同时提供仅成功样本的 seen_p50 / seen_p95。缺依据样本不应进入送审，计算时仍保留在相应分母。","",
       "## 送审与逐篇盲读","",
       "| 并发/版本 | 材料 | 提交 | 同版待审 | 有据且可送审 | 越界/缺料误放 | 有据稿带校验告警未送审 | 有据稿无告警仍未送审 | 忠实度待判 | 无稿 |",
       "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",*quality,"",
       "误放和误拦明细按判读编号、材料、首屏正文、实际门禁和审核单在 field-quality.json 对齐。以真实审核单计入同版待审。按钮可用与待审单可分别复核，稿件忠实度为本轮复核判断。","",
       "## 执行链","",
       "| 并发/版本 | 原生会话 | 模型步 | 原生写尝试 | 各任务不同正文之和 | 定向修订会话 | 异常有据找回 | 错误零落稿 |",
       "|---|---:|---:|---:|---:|---:|---:|---:|",*explain,""]
    return "\n".join(output)
if __name__=="__main__":print(build())
