"""Check paired first-stable-frame results and ground the two-file shipping diff."""
from collections import Counter
from pathlib import Path
from difflib import unified_diff
from run import HERE,ENTRY,read,save
from verify import verify,lines
from replay_provider import fingerprint

def main(names):
    report={}
    for name in names:
        root=HERE/'runs'/name
        group={}
        for label in ('baseline','candidate2'):
            f=root/label
            checks=verify(f,lines(root/'provider.jsonl'))
            cases={}
            for key, evidence in checks['cases'].items():
                observed=read(f/key/'text-pixels.json')
                issue=read(f/key/'ui-evidence.json')
                assert observed['restored'] and observed['windowScroll']==observed['editorScroll']==0
                visible=observed['visible']
                basis=evidence['first_screen_basis']
                expect=key in ('diag-02','diag-06')
                if label=='candidate2':
                    assert visible and basis==expect
                    if expect:assert observed['editable']
                cases[key]=dict(visible=visible,editable=observed['editable'],basis=basis,expected_basis=expect,rect=observed['glyph_bbox'],
                               glyph_pixels=observed['stable_changed_pixels'],sample=observed['substantive_phrase'],state=observed['state'],
                               revision=observed['head_revision'],dom_digest=read(f/key/'detail.json')['task']['head']['content_digest'],
                               video_frame='stable-viewport.png',response_generation=evidence['generation_status'],gates=[evidence.get('direct_gate'),evidence.get('gateway_gate')])
            group[label]={'cases':cases,'body_visible':sum(r['visible'] for r in cases.values()),
                          'editable_with_body_and_basis':sum(r['expected_basis'] and r['visible'] and r['basis'] and r['editable'] for r in cases.values()),
                          'audit':checks['audit']}
        for k,row in group['baseline']['cases'].items():
            new=group['candidate2']['cases'][k]
            for attr in ('state','revision','dom_digest','gates','response_generation'):
                assert row[attr]==new[attr]
        report[name]=group
    patches=[]
    for rel,h in read(HERE/'candidate2-manifest.json').items():
        base=ENTRY/'D-debug4'/rel
        ground=HERE.parent/'grounding/candidate2'/rel
        updated=HERE/'candidate2'/rel
        assert fingerprint(base)==fingerprint(ground)==h['before'] and fingerprint(updated)==h['after']
        patches.extend(unified_diff(base.read_text('utf8').splitlines(True),updated.read_text('utf8').splitlines(True),fromfile='a/'+rel,tofile='b/'+rel))
    (HERE/'layout.patch').write_text(''.join(patches),encoding='utf8',newline='\n')
    save(HERE/'layout-verified.json',report)
if __name__=='__main__':
    import sys
    main(sys.argv[1:] or ['layout-720','layout-900'])
