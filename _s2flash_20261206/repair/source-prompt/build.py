from pathlib import Path
import hashlib,json,difflib,shutil,subprocess,sys
r=Path(__file__).resolve().parent
base=r.parent/'release01'
rules=r.parent/'article-scope'
pair=r.parent/'source-combined'
key='harness-v1/scenarios/dsh_generator.py'
rule='harness-v1/scenarios/s2_grounding.py'
text=('按来源分句。只有条文本身载明的事项才写“根据某条”；本次办理记录中的事实、时限和联系人可另句写“本次记录载明……”，'
      '一般任务说明另句交代。材料写有“本次办理记录”只表明有记录，写明由谁撰写、留存时须有相应原文。\n')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def manifest(tree):return {p.relative_to(tree).as_posix():sha(p) for p in tree.rglob('*') if p.is_file()}
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')
def check(tree):
    actual=manifest(tree/'candidate')
    assert actual==json.loads((tree/'sha256.json').read_bytes())
    return actual
a,b=check(base),check(rules)
assert {k for k in a if a[k]!=b[k]}=={rule}
if not (r/'candidate').exists():
    shutil.copytree(base/'candidate',r/'candidate')
    f=r/'candidate'/key
    before=f.read_bytes()
    anchor=b'            if (previous or {}).get("repair_parent_digest"):'
    assert before.count(anchor)==1
    new='            prompt += '+json.dumps(text,ensure_ascii=False)+'\n'
    f.write_bytes(before.replace(anchor,new.encode()+anchor))
c=manifest(r/'candidate')
assert a.keys()==c.keys() and {k for k in a if a[k]!=c[k]}=={key}
save(r/'sha256.json',c)
patch=difflib.unified_diff((base/'candidate'/key).read_text('utf8').splitlines(True),(r/'candidate'/key).read_text('utf8').splitlines(True),'a/'+key,'b/'+key)
(r/'08-source-prompt.diff').write_bytes(''.join(patch).encode())
save(r/'seal.json',dict(files=len(c),manifest_sha256=sha(r/'sha256.json'),parent_sha256=sha(base/'sha256.json'),changed=[key],patch_sha256=sha(r/'08-source-prompt.diff')))
pair.mkdir(exist_ok=True)
if not (pair/'candidate').exists():
    shutil.copytree(rules/'candidate',pair/'candidate')
    shutil.copyfile(r/'candidate'/key,pair/'candidate'/key)
d=manifest(pair/'candidate')
assert b.keys()==d.keys() and {k for k in b if b[k]!=d[k]}=={key} and {k for k in c if c[k]!=d[k]}=={rule}
save(pair/'sha256.json',d)
save(pair/'seal.json',dict(files=len(d),manifest_sha256=sha(pair/'sha256.json'),vs_rules=[key],vs_prompt=[rule],rules_manifest=sha(rules/'sha256.json'),prompt_manifest=sha(r/'sha256.json')))
renderer=r.parents[1]/'runtime/prompt01/check.py'
def render(t):return json.loads(subprocess.check_output([sys.executable,'-B',str(renderer),str(t/'candidate')]))
old,prompt,combined=render(base),render(r),render(pair)
assert prompt==combined
for k in old:
    if k.startswith('S2:'):assert prompt[k].count(text)==1 and prompt[k].replace(text,'')==old[k]
    else:assert prompt[k]==old[k]
save(pair/'render-checks.json',{k:dict(sha256=hashlib.sha256(prompt[k].encode()).hexdigest(),added_chars=len(prompt[k])-len(old[k])) for k in old})
print(sha(r/'sha256.json'),sha(pair/'sha256.json'))
