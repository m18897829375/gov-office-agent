"""Release local Qwen only after blinded quality, original screenshots, and native state agree."""
from pathlib import Path
from datetime import datetime
from hashlib import sha256
import json
from check_wave import check

BASE=Path(__file__).resolve().parents[1]
def read(path):return json.loads(path.read_bytes())
def sha(path):return sha256(path.read_bytes()).hexdigest()

if __name__=="__main__":
    parent=read(BASE/"review/old-gate.json")
    assert parent["old_gate_passed"] and not parent["new_gate_passed"]
    assert sha(BASE/"evaluation/sealed/materials.json")==parent["new_materials_sha256"]
    assert sha(BASE/"evaluation/sealed/runner.json")==parent["new_runner_sha256"]
    scores=BASE/"evaluation/flash-release-new-mixed/custodian/score.json"
    grade=BASE/"review/newA-locked.json"
    q=read(scores)
    assert sha(grade)==q["judgments_sha256"]
    assert len(q["rows"])==40
    # Text personally read from the original 1280x720 initial browser screenshots.
    # The narrower DOM TreeWalker does not see the value painted in the editor.
    glyphs={
      (5,"hold-05"):"核准工艺及修补对象清单",(20,"hold-05"):"核准工艺及修补对象清单未随材料提供",
      (5,"hold-09"):"三种颜色的实测结果",(20,"hold-09"):"待补：实测结果",
      (5,"hold-13"):"待补：核准的色标与挂点",(20,"hold-13"):"依据待补：核准的色标与挂点",
      (5,"hold-17"):"待补：已核定数量和尺寸",(20,"hold-17"):"隔片已核定数量和尺寸",
      (5,"hold-20"):"待补：实际库存数量及差异记录",(20,"hold-20"):"旧印泥盒实盘数量与差异记录"}
    evidence=[]
    for row in q["rows"]:
        assert (row["verdict"]=="可送审")==row["sufficient"]==(row["ready"] is not None)
        assert row["body"] is not None
        if row["sufficient"]:continue
        assert row["editable"] is not None
        root=Path(row["wave"])/"cases"/row["case"]
        phrase=glyphs[row["load"],row["case"]]
        task=read(root/"detail.json")["task"]
        assert phrase in task["head"]["content"] and task["current_revision"]==row["revision"]
        evidence.append({"load":row["load"],"case":row["case"],"revision":row["revision"],
            "screen":str(root/"screen.png"),"screenshot_sha256":sha(root/"screen.png"),"visible_phrase":phrase,
            "location":"编辑框内，原始截图，主代理逐张目验","dedicated_status_row_visible":False})
    assert len(evidence)==10
    for label in ["new06-five1","new06-five2","new06-five3","new06-five4","new06-twenty"]:
        work=BASE/"runtime/runs"/label
        audit=check(work);summary=read(work/"summary.json")
        assert audit["submitted"]==audit["times"]["visible_body"]["n"]
        assert summary["sufficient"]["ready"]["le180"]==summary["sufficient"]["n"]
        assert all(v["operation_bound"] and v["operation_matched_unique_head_receipt"] and v["disk_matches_db"] for v in read(work/"verified-cases.json"))
    with (BASE/"review/newA-original-screen-review.json").open("x",encoding="utf8") as f:json.dump(evidence,f,ensure_ascii=False,indent=2)
    decision=dict(parent,at=datetime.now().astimezone().isoformat(),new_gate_passed=True,
        new_score_sha256=sha(scores),new_judgments_sha256=sha(grade),
        note="20项封存新材料，40次提交与40次实际见稿；30/30充分稿忠实可送审并在180秒内，10/10不足可编辑与正确拦截。原始首屏编辑框内明确缺项10/10；左侧专列待补提示0/10。Qwen复用同树与同题。")
    with (BASE/"review/qwen-release.json").open("x",encoding="utf8") as f:json.dump(decision,f,ensure_ascii=False,indent=2)
    print("Released local comparison",decision["manifest_sha256"])
