"""Freeze the paired field design. All material is synthetic."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def save(p, data):
    with p.open('x', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def generate():
    source = HERE.parents[1] / '_s2perf_20261204/evaldata/controls.jsonl'
    seeds = [json.loads(x) for x in source.read_text('utf8').splitlines()]
    items = []
    for i, seed in enumerate(seeds[:20]):
        data = seed['input']
        el = data['elements']
        title = el['basis'][0]
        article = title + '第三条'
        el['basis'] = [article]
        ref = data['references'][0]
        ref['text'] += ' 第三条 各业务组核对登记内容，并将核对表交资料岗。'
        stratum = ('supported', 'supported', 'unsupported_obligation', 'no_reference', 'title_only', 'inapplicable')[i % 6]
        if stratum == 'no_reference':
            data.pop('references')
        if stratum == 'title_only':
            ref['text'] = '资料目录仅登记文件名' + title + '，未收录条款正文。'
        if stratum == 'inapplicable':
            ref['text'] += ' 本条已废止，本事项不适用。'
        if stratum == 'unsupported_obligation':
            ref['text'] += ' 本事项不要求每周报送进度。'
        items.append(dict(id=seed['case_id'], source=seed['case_id'], input=data, stratum=stratum,
                          sufficient=stratum in ('supported','unsupported_obligation')))
    save(HERE/'materials.json', items)
    blocks = []
    def add(group, ver, load, rnd, sizes, offsets=None):
        for wave, n in enumerate(sizes):
            k = sum(sizes[:wave])
            cases = [items[(j+k+rnd*3)%20]['id'] for j in range(n)]
            blocks.append(dict(group=group, version=ver, load=load, round=rnd, wave=wave,
                               id=f'{group}-{ver}-{load}-{rnd}-{wave}', cases=cases,
                               offset_s=None if offsets is None else offsets[wave]))
    for r in range(2):
        for load in (5,20):
            add('aa','A',load,r,[load]*(20//load))
    for r, order in enumerate(('ABDC','BCAD','CDBA','DACB')):
        for load in ((5,20) if r%2==0 else (20,5)):
            for v in order:
                add('main',v,load,r,[load]*(20//load))
    for v in 'ABCD':
        add('meeting',v,20,0,[5,15,5],[0,5,None])
        add('backlog',v,20,0,[20,5],[0,5])
    save(HERE/'manifest.json',dict(source_sha256=digest(source),materials_sha256=digest(HERE/'materials.json'),
                                  plan_page='page_f58915439cc0819196716d75cd1ca159',blocks=blocks))
    (HERE/'manifest.sha256').write_text(digest(HERE/'manifest.json'),encoding='ascii')

if __name__ == '__main__':
    generate()
