"""Count saved-glyph comparisons and rebind each visible result to its original native draft."""
import hashlib
import json
from pathlib import Path
R=Path(__file__).resolve().parents[1]
def read(p):return json.loads(p.read_bytes())

def check():
    rows=[]
    for n in (5,20):
        s=R/f"browser/second-view/completed-waves-{n}"
        w=next((R/"field/live").glob(f"*-candidate-{n}"))
        ids=read(w/"launch.json")["cases"]
        for width in (1280,1440):
            for variant in ("baseline","candidate2"):
                count=seen=need=triple=0
                for case in ids:
                    d=s/variant/str(width)/case
                    result=read(d/"result.json")
                    if result["original_http"]!=201:
                        assert not result["body_visible"];continue
                    original=read(w/"cases"/case/"detail.json")["task"]
                    assert result["task"]==original["id"] and result["same_revision"]==original["current_revision"]
                    assert result["session"]==original["head"]["dsh_session_id"]
                    assert result["digest"]=="sha256:"+hashlib.sha256(original["head"]["content"].encode()).hexdigest()
                    glyph=read(d/"text-pixels.json")
                    assert glyph["windowScroll"]==0 and glyph["editorScroll"]==0 and glyph["restored"]
                    assert glyph["visible"]==result["body_visible"]
                    if glyph["visible"]:assert glyph["stable_changed_pixels"]>=24 and glyph["unobscured_glyphs"] and (d/"text-pixels.png").is_file()
                    count+=1;seen+=glyph["visible"];need+=result["basis_expected"]
                    triple+=bool(result["basis_expected"] and result["basis_visible"] and result["editor"] and glyph["visible"])
                rows.append(dict(n=n,width=width,arm=variant,source_bodies=count,visible=seen,basis_expected=need,body_editor_basis=triple))
    return rows
if __name__=="__main__":print(json.dumps(check(),ensure_ascii=False,indent=2))
