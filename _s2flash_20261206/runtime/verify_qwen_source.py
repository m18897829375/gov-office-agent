"""Read-only local-Qwen verification: source, browser inputs, denominator and route deltas."""
from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import socket

HERE=Path(__file__).resolve().parent
STUDY=HERE.parent
ROOT=STUDY.parent
Q=STUDY/"evaluation/qwen"
def rd(path):return json.loads(path.read_bytes())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def lines(path):return [json.loads(line) for line in path.read_text("utf8").splitlines() if line.strip()]
def distribution(rows,key):
    values=sorted(r[key] for r in rows if r.get(key) is not None)
    def quant(d,q):
        n=math.ceil(d*q)
        return round(values[n-1],3) if n and n<=len(values) else None
    return dict(n=len(rows),seen=len(values),le180=sum(v<=180 for v in values),
                all_p50=quant(len(rows),.5),all_p95=quant(len(rows),.95),
                seen_p50=quant(len(values),.5),seen_p95=quant(len(values),.95))
def totals(rows):
    suff=[r for r in rows if r["sufficient"]]; lack=[r for r in rows if not r["sufficient"]]
    def section(rs):
        return dict(count=len(rs),visible=sum(r["initial_visible"] is True for r in rs),body=distribution(rs,"body_s"),
                  ready=distribution(rs,"ready_s"),editable=distribution(rs,"editable_s"),
                  pending=sum(r["same_revision_pending"] for r in rs),http=dict(Counter(r["http_status"] for r in rs)))
    return {k:section(v) for k,v in [("all",rows),("sufficient",suff),("insufficient",lack)]}

def verify():
    plan=rd(Q/"plan.json");release=rd(STUDY/"review/qwen-release.json")
    manifest=rd(Path(release["manifest"]));assert sha(Path(release["manifest"]))==release["manifest_sha256"]
    old_plan=rd(ROOT/"_s2advance_20261206/field/plan.json")
    oldmat=ROOT/"_s2repair_20261205/field/materials-v2.json";newmat=STUDY/"evaluation/sealed/runner.json"
    assert plan["new_materials"]==sha(newmat) and plan["old_materials"]==sha(oldmat)
    materials={g:{x["id"]:x for x in rd(p)} for g,p in [("old",oldmat),("new",newmat)]}
    by_load={};out={};all_rows=[];last_end=0
    for wave in plan["waves"]:
        n=wave["load"];name=wave["name"];group=wave["kind"];offset=wave["offset"]
        attempts=list((Q/"runs"/name).glob("attempt-*"))
        target,=[v for v in attempts if (v/"complete.json").exists()]
        assert sum(len(list(p.glob("*/launch.json"))) for p in attempts)==1
        w=target/f"1-candidate-{n}";d=rd(w/"prepared.json");launch=rd(w/"launch.json");end=rd(w/"end.json")
        assert d["seal"]==release["manifest_sha256"] and launch["start"]>=last_end and end["admitted"]==n
        last_end=end["end"]
        actual=rd(w/"registered.json");ids=actual["cases"]
        expected=old_plan[f"cases{n}"] if group=="old" else list(materials["new"])[offset:offset+n]
        assert ids==expected==launch["cases"] and len(ids)==n
        for case in ids:
            c=w/"cases"/case
            assert rd(c/"input.json")==materials[group][case]["input"]
            timeline=lines(c/"timeline.jsonl")
            assert sum(r["kind"]=="request" for r in timeline)==1
        changes=[k for k,v in manifest.items() if sha(w/"work"/k)!=v]
        assert changes==["harness-v1/dsh/profile/cordis.patch.yml"]
        profile=w/"work"/changes[0]
        expect=(Path(release["source"])/changes[0]).read_bytes().replace(b"http://127.0.0.1:6017/v1",b"http://127.0.0.1:6020/v1")
        assert profile.read_bytes()==expect==(w/"home/profiles/biz/cordis.patch.yml").read_bytes()
        pre,post=rd(w/"preflight.json"),rd(w/"postflight.json");before=rd(target/"before.json")
        for s in (before,pre,post):
            assert s["same_pacer_config"] and s["model"][0]["id"]=="moe-a3b" and s["model"][0]["root"].endswith(plan["model_root_basename"])
        assert before["idle"] and pre["idle"]
        route=rd(w/"route-reconciliation.json")
        observed=rd(w/"verified-cases.json")
        assert [r["case"] for r in observed]==ids
        providers=Counter()
        for p in (w/"runtime/dsh").glob("*/session.v4.jsonl"):
            for e in lines(p):
                if e["type"]=="request/context":
                    providers[e["data"]["provider"]+"/"+e["data"]["model"]]+=1
        with socket.socket() as sk:
            sk.settimeout(.4);closed=sk.connect_ex(("127.0.0.1",d["port"]))!=0
        assert closed
        out[name]=dict(n=n,submitted=end["admitted"],source_sha256=d["seal"],profile_sha256=sha(profile),
            workbench_closed=closed,verified_inputs=n,preflight_idle=pre["idle"],postflight_idle=post["idle"],
            gpu=pre["gpu"],vllm=pre["vllm"],tunnel=pre["ssh_port"],pacer_pid=pre["pacer_pid"],
            native_context_models=dict(providers),start=launch["start"],end=end["end"],native_steps=route["native_step_starts"],
            pacer_released=route["pacer_released"],pacer_states=route["pacer_states"],engine_success_delta=route["engine_success_delta"],
            model_count_difference=route["count_difference"],verified_sha256=sha(w/"verified-cases.json"))
        by_load.setdefault(group+str(n),[]).extend(observed)
        all_rows.extend(observed)
    assert len(all_rows)==65 and max(len(v) for v in by_load.values())==20
    return dict(release_sha256=sha(STUDY/"review/qwen-release.json"),plan_sha256=sha(Q/"plan.json"),waves=out,
             groups={k:totals(v) for k,v in by_load.items()},native_steps=sum(r["native_steps"] for r in out.values()),
             pacer_released=sum(r["pacer_released"] for r in out.values()),engine_delta=sum(r["engine_success_delta"] for r in out.values()),
             assessment="原生步、Pacer放行、引擎成功计数为逐波窗口核对；三层没有共同逐请求ID。")
if __name__=="__main__":
    result=verify()
    with (HERE/"qwen06-closeout.json").open("x",encoding="utf8") as fp:json.dump(result,fp,ensure_ascii=False,indent=2)
    print('verified 65 submissions',result['native_steps'],result['pacer_released'],result['engine_delta'])
    for k,g in result['groups'].items():print(k,g['all']['visible'],g['sufficient']['ready'],g['insufficient']['ready'],g['all']['http'])
