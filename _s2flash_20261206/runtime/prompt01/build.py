from pathlib import Path
import hashlib
import json
import shutil
import difflib

HERE=Path(__file__).resolve().parent
BASE=HERE.parents[1]/"repair/link-fix"
NEW=HERE/"candidate"
KEY="harness-v1/scenarios/dsh_generator.py"
PARENT="4c8b5426ec467b5741b0f2c0aaf309260d71b3254c7021519fcd2206c3ba2fe4"
TEXT=(
    "逐句区分当前事项的事实、明确交办和待核信息。可用自己的话陈述材料已经记载的事实；"
    "交办须有原文授权，并保留责任人、动作、对象、接收方、频次、条件和免报范围。"
    "标为历史体例、参考样稿的文字仅供行文格式参考。\n"
    "按本事项所处阶段落笔。已办报告写材料记载的办理动作和结果；没有后续交办时，"
    "不向收文方布置跟踪、留存或反馈。正文末段可写材料已有的期限或结果；"
    "缺项可写待核占位，不为凑足三段增设要求。\n"
    "材料不足时仍保存有据的可编辑草稿。要素表列明依据而未提供原文时，可写"
    "“要素表列有……，未提供原文，【依据待补】”；不声称已经依该条款执行。"
    "其他必需缺项写明【待补：具体缺项】。没有材料支持的受理、进展、台账记录、"
    "补正职责均不写；也不要把拟办或应办写成已报告、已确认或已归档。\n"
)
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),"utf8")
if __name__=="__main__":
    assert sha(BASE/"sha256.json")==PARENT and not NEW.exists()
    parent=json.loads((BASE/"sha256.json").read_bytes())
    for key,expected in parent.items():
        src=BASE/"candidate"/key
        dest=NEW/key
        assert sha(src)==expected and dest.resolve().is_relative_to(NEW)
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dest)
    f=NEW/KEY
    raw=f.read_bytes()
    anchor=b'            if (previous or {}).get("repair_parent_digest"):'
    assert raw.count(anchor)==1
    lines=TEXT.splitlines(keepends=True)
    code='            prompt += (\n'+''.join('                '+json.dumps(line,ensure_ascii=False)+'\n' for line in lines)+'            )\n'
    if b'\r\n' in raw:code=code.replace('\n','\r\n')
    f.write_bytes(raw.replace(anchor,code.encode()+anchor))
    manifest={k:sha(NEW/k) for k in parent}
    assert [k for k in parent if manifest[k]!=parent[k]]==[KEY] and len(manifest)==681
    diff=''.join(difflib.unified_diff((BASE/"candidate"/KEY).read_text("utf8").splitlines(True),f.read_text("utf8").splitlines(True),'a/'+KEY,'b/'+KEY))
    (HERE/"s2-prompt.diff").write_bytes(diff.encode())
    save(HERE/"sha256.json",manifest)
    save(HERE/"seal.json",dict(files=len(manifest),changed=[KEY],manifest_sha256=sha(HERE/"sha256.json"),
        parent_manifest_sha256=PARENT,patch_sha256=sha(HERE/"s2-prompt.diff")))
