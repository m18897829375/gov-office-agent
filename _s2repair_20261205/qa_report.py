from pathlib import Path
from collections import defaultdict
import json,re,sys,xml.etree.ElementTree as ET
from qa_versions import area,sha,write
def rows(file):
    node=ET.parse(file).getroot()
    got={}
    for item in node.iter('testcase'):
        key=item.get('classname')+'::'+item.get('name')
        if key in got: raise ValueError('duplicate testcase '+key)
        got[key]=next((kind for kind in ['failure','error','skipped'] if item.find(kind) is not None),'pass')
    return got
def classify(p):
    p='/'+p
    if '/tests/' in p or '.test.js' in p: return 'tests'
    if '/deploy/' in p: return 'deployment'
    if any(x in p for x in ['/templates/','/prompts/','/skills/','/profile/']): return 'templates-profiles-skills'
    if '/web/' in p: return 'web'
    return 'application-or-other'
def compare(v,tag,prev=None):
    q=area/'qa'/v
    suite=rows(q/tag/'pytest.xml')
    outcome={key:sum(v==key for v in suite.values()) for key in ['pass','failure','error','skipped']}
    groups=defaultdict(list)
    if prev:
        delta=json.loads((q/'changes.json').read_text('utf8'))
        for p in delta: groups[classify(p)].append(p)
    base=rows(area/'qa/A/candidate/pytest.xml') if v!='A' else suite
    def packed(v):
        b=area/'qa'/v/'build/work/harness-v1/deploy/bundle'
        j=json.loads((b/'manifest.json').read_text('utf8'))
        return {f['path']:f['sha256'] for f in j['components']['tree']}
    pack=packed(v)
    dep_diff=[]
    if prev:
        old=packed(prev)
        dep_diff=[p for p in sorted(set(old)|set(pack)) if old.get(p)!=pack.get(p)]
    build=json.loads((q/'build/work/harness-v1/deploy/bundle/BUILD-PROVENANCE.json').read_text('utf8'))
    text=(q/tag/'node.log').read_text('utf8')
    node={k:int(m[1]) for k in ['tests','pass','fail','skipped'] if (m:=re.search(r'(?m)^.*?\b'+k+r' (\d+)\s*$',text))}
    report={'version':v,'manifest_sha256':sha(q/'sha256.json'),'files':len(json.loads((q/'sha256.json').read_text('utf8'))),'source_changes':groups,'pytest':outcome,'node':node,'web_syntax_exit':json.loads((q/tag/'exit-codes.json').read_text('utf8'))['web-syntax'],'failed_ids':[k for k,s in suite.items() if s in ('failure','error')],'skipped_ids':[k for k,s in suite.items() if s=='skipped'],'new_failures_vs_A':[k for k,s in suite.items() if s in ('failure','error') and base.get(k) not in ('failure','error')],'removed_tests_vs_A':sorted(set(base)-set(suite)),'new_tests_vs_A':sorted(set(suite)-set(base)),'removed_failures_vs_A':[k for k,s in base.items() if s in ('failure','error') and suite.get(k)=='pass'],'bundle':{'files':build['tree_files'],'fingerprint':build['tree_fingerprint'],'source_consistent':build['tree_consistent'],'platforms':list(build['profiles']),'changes_from_previous':dep_diff,'suite':rows(q/'build/pytest.xml')}}
    write(q/'verification.json',report)
    print(v,outcome,node,'new failures',report['new_failures_vs_A'],'new-case count',len(report['new_tests_vs_A']),'bundle-delta',len(dep_diff))
if __name__=='__main__':compare(*sys.argv[1:])
