"""Isolated negative controls on a recorded r3. No mutation of the E2E runtime."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
import sys
from run import HERE,read,save

def check(folder):
    repo=folder/'work/harness-v1'
    sys.path[:0]=[str(repo),str(repo/'src')]
    from review.service import ReviewService
    from scenarios.service import ScenarioService
    from review import ReviewNotFound
    view=read(folder/'field-34/detail.json')['task']
    runtime=folder/'runtime'
    meta=next(read(p) for p in (runtime/'dsh').glob('*/meta.json') if read(p).get('business_task_id')==view['id'])
    op=meta['creation_operation_id']
    receipts=ReviewService.dsh_write_evidence(view['id'],runtime,operation_id=op)
    assert not ReviewService.dsh_write_evidence(view['id'],runtime,operation_id=op+'wrong')
    result={}
    for case in ('matched','wrong-operation','wrong-creator','hidden-task','no-receipt','ambiguous-author','db-sha','artifact-sha','disk-missing','wrong-session','manual-head'):
        task=deepcopy(view)
        evidence=deepcopy(receipts)
        actor=SimpleNamespace(user_id='reviewer-01' if case=='wrong-creator' else view['created_by'])
        head=task['head']
        revision=head['revision']
        if case=='no-receipt':evidence={}
        if case=='ambiguous-author':evidence[revision].add((head['content_digest'],'different-session'))
        if case=='wrong-session':head['dsh_session_id']='different-session'
        if case=='db-sha':head['content_digest']='sha256:bad'
        if case=='artifact-sha':head['artifact_digest']='sha256:bad'
        if case=='disk-missing':head['artifact_path']='absent-draft.md'
        if case=='manual-head':head['source']='manual'
        def get_task(*args,**kwargs):
            if case=='hidden-task': raise ReviewNotFound('unavailable')
            return task
        calls=[]
        review=SimpleNamespace(get_task=get_task,dsh_write_evidence=lambda *a,**kw:evidence if kw['operation_id']==op else {},bind_dsh_session=lambda *args:calls.append(args))
        service=SimpleNamespace(_dsh_root=runtime,_rt=SimpleNamespace(root=runtime),_review=review)
        value=ScenarioService.confirmed_interrupted_draft(service,view['id'],actor,op+'wrong' if case=='wrong-operation' else op)
        assert bool(value)==bool(calls)==(case=='matched'),case
        result[case]=dict(returned_revision=value['revision'] if value else None,binding_calls=len(calls))
    return result

if __name__=='__main__':
    root=HERE/'runs'/sys.argv[1]
    save(root/'binding-negative-controls.json',{v:check(root/v) for v in ('baseline','candidate')})
