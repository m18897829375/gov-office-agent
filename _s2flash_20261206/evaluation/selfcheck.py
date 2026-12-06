"""Verify packet and denominator mechanics on the four archived E235 waves, offline."""
import tempfile
from argparse import Namespace
from pathlib import Path
import review

def main():
    plan=review.read(review.ROOT/"_s2advance_20261206/field/plan.json")
    live=review.ROOT/"_s2advance_20261206/field/live"
    waves=[dict(label=l,load=n,cases=plan[f"cases{n}"],path=str(live/f"{i}-{l}-{n}"))
           for i,(l,n) in enumerate(plan["order"],1)]
    with tempfile.TemporaryDirectory(dir=review.HERE) as temp:
        t=Path(temp); dest=t/"pack"
        review.write(t/"index.json",waves)
        review.pack(Namespace(old=True,index=t/"index.json",dest=dest))
        packets=review.read(dest/"reviewer/packets.json")
        assert len(packets)==47
        assert all(set(x)=={"id","input","draft"} and set(x["input"])<={"doc_type","elements","references"} for x in packets)
        judgments=t/"mechanical-test.json"
        review.write(judgments,[dict(id=x["id"],verdict="须改稿",reason="仅测试计数") for x in packets])
        review.score(Namespace(dest=dest,judgments=judgments))
        result=review.read(dest/"custodian/score.json")
        assert len(result["rows"])==50 and sum(r["verdict"]=="无稿" for r in result["rows"])==3
        assert sum(g["n"] for g in result["groups"] if g["sufficient"] is None)==50
    print("Offline regression passed: 50 archived attempts, 47 first drafts, 3 no-body attempts retained")

if __name__=="__main__": main()
