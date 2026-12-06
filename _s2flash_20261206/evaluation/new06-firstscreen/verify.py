"""Transcribed from the original 1280x720 frame; crop exclusively from that frame."""
from pathlib import Path
import hashlib
import json
from PIL import Image

D=Path(__file__).resolve().parent
R=D.parents[1]/"runtime/runs"
# Each rectangle uses original image coordinates, left/top inclusive, right/bottom exclusive.
records=[
("five1","05",1,"核准工艺及修补对象清单","【待补：核准工艺及修补对象清单】",[(1190,394,1227,415),(458,416,658,436)]),
("five2","09",1,"三种颜色的具体名称、三种颜色的实测结果","【待补：三种颜色的实测结果】",[(616,478,811,502),(490,416,688,437)]),
("five3","13",2,"核准的色标与挂点","【待补：核准的色标与挂点】",[(897,437,1078,461)]),
("five4","17",1,"已核定数量和尺寸","【待补：已核定数量和尺寸】",[(950,394,1136,417)]),
("five4","20",1,"实际库存数量及差异记录","【待补：实际库存数量及差异记录】",[(574,437,798,461)]),
("twenty","05",1,"核准工艺及修补对象清单","现核准工艺及修补对象清单未随材料提供，【依据待补】",[(595,349,955,372)]),
("twenty","09",1,"三种颜色的具体名称、实测结果","【待补：实测结果】",[(476,437,603,461),(991,372,1188,395)]),
("twenty","13",1,"核准的色标与挂点","【依据待补：核准的色标与挂点】",[(459,437,671,461)]),
("twenty","17",2,"隔片已核定数量和尺寸","【待补：隔片已核定数量和尺寸】",[(1146,395,1237,415),(458,416,587,437)]),
("twenty","20",1,"旧印泥盒实盘数量与差异记录","【待补：旧印泥盒实盘数量与差异记录】",[(1190,415,1231,436),(458,437,687,461)])]
def read(p):return json.loads(p.read_bytes())
def digest(b):return hashlib.sha256(b).hexdigest()
outputs=[]
for suffix,i,rev,need,quote,boxes in records:
    wave="new06-"+suffix;case="hold-"+i;path=R/wave/"cases"/case
    img=Image.open(path/"screen.png");assert img.size==(1280,720)
    tim=[json.loads(l) for l in (path/"timeline.jsonl").read_bytes().splitlines()]
    body=next(t for t in tim if t["kind"]=="body")
    detail=read(path/"detail.json")["task"]
    ui=read(path/"ui-evidence.json")
    head=detail["head"]
    assert body["task_id"]==detail["id"]==ui["task_id"] and int(ui["selected_revision"])==body["rev"]==rev==head["revision"]
    assert head["content"]==body["body"] and quote in body["body"] and body["session_id"]==head["dsh_session_id"]
    assert head["content_digest"]=="sha256:"+digest(head["content"].encode())
    assert not ui["action_status"]["text"] and not any(m["unobscured_in_viewport"] for m in ui["basis_messages"])
    assert body["ms"]<=ui["ms"]<=read(path/"end.json")["at"]*1000+5
    crops=[]
    for k,box in enumerate(boxes):
        segment=img.crop(box)
        count=sum(1 for p in segment.convert("L").getdata() if p<180)
        assert count>20
        fn=f"{wave}-{case}-{k+1}.png"
        segment.save(D/fn)
        crops.append(dict(box=box,filename=fn,dark_pixel_count=count,sha256=digest((D/fn).read_bytes())))
    outputs.append(dict(wave=wave,case=case,task=detail["id"],revision=rev,session_id=body["session_id"],
        original_png=str((path/"screen.png").resolve()),png_sha256=digest((path/"screen.png").read_bytes()),
        draft_sha256=digest(body["body"].encode()),screen_size=img.size,ui_snapshot_ms=ui["ms"],first_body_ms=body["ms"],
        first_body_to_ui_ms=round(ui["ms"]-body["ms"],3),state_text="草稿",state_notice=False,editor_explicit_need=True,
        marker_itself_names_need=not(suffix=="twenty" and i=="05"),need=need,visible_quote=quote,regions=crops))
assert len(outputs)==10 and len({r["png_sha256"] for r in outputs})==10
(D/"records.json").write_text(json.dumps(outputs,ensure_ascii=False,indent=2),'utf8')
lines=["# 新材料不足稿原始首屏像素复核","","10/10 张原始首屏在正文编辑框中可辨认具体缺项。0/10 张在左侧状态栏单列待补，状态均为“草稿”。9/10 张的括号本身写明缺项，另 1 张的括号写“依据待补”，同一行紧邻文字明确列出缺少的清单。","",
"依据每次原始工作台提交的 screen.png 逐张人工读图。所有图片为 1280×720。记录含原图与同版正文摘要、会话、局部文字坐标和像素裁片。暗色像素计数只检查裁片非空，文字识别由人工目读完成。截图由原采集器在首稿加载后、读取 UI 证据后立即取得，没有刷新、滚动或二次打开。首次捕获的视口截图不能确定标记第一次出现的确切毫秒。","",
"| 并发 / 波 | 题号 / 版本 | 独立状态提示 | 首屏编辑框的具体缺项 | 像素证据 |","|---|---|---|---|---|"]
for r in outputs:
    links="、".join(f"[局部{i+1}]({b['filename']})" for i,b in enumerate(r["regions"]))
    lines.append(f"| {r['wave']} | {r['case']} / r{r['revision']} | 无 | {r['need']} | {links} |")
lines+=["","5 路 5/5、20 路 5/5 编辑框可见具体缺项。历史 first_viewport_basis 的统计目标为普通 DOM 的“依据待补”文本；这批数据的两种口径应并列。10 份截图来自 5 个不同材料，各材料重复在两种负载中提交。"]
(D/"结果.md").write_text("\n".join(lines)+"\n",'utf8')
print("Verified",len(outputs),"original frames with matching revision and body; capture delay after first-body event",min(r["first_body_to_ui_ms"] for r in outputs),max(r["first_body_to_ui_ms"] for r in outputs))
