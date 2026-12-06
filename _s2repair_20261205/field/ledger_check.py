"""Non-network regression of all-denominator ranks and time-line joining."""
import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path
from ledger import rank,report
from runner import read,save,frozen

def test():
    assert rank([1]*75+[None]*5,.95) is None
    assert rank([1]*76+[None]*4,.95)==1
    b,m=frozen()
    w=next(w for w in b if w['group']=='main')
    c=w['cases'][0]
    with tempfile.TemporaryDirectory() as temp:
        root=Path(temp)
        cell=root/f"main-{w['version']}-{w['load']}"
        task=cell/w['id']/f'00-{c}'
        task.mkdir(parents=True)
        save(root/'prepared.json',{'runtime':str(root)})
        save(cell/'binding.json',{'prepared':str(root)})
        events=[dict(kind='submit',ms=1000),dict(kind='http',ms=2300,status=200,task_id='sim'),dict(kind='body',body='测试',task_id='sim',rev=1,ms=2500),dict(kind='editable',body='测试',task_id='sim',rev=1,ms=2600)]
        (task/'timeline.jsonl').write_text('\n'.join(json.dumps(e) for e in events),'utf8')
        (root/'draft.md').write_bytes('测试'.encode())
        digest='sha256:'+hashlib.sha256('测试'.encode()).hexdigest()
        with sqlite3.connect(root/'review.db') as db:
            db.execute('create table revisions(task_id text,revision integer,content text,dsh_session_id text,validation_json text,created_at text,output_json text,content_digest text,artifact_digest text,artifact_path text)')
            db.execute("insert into revisions values('sim',1,'测试','sim-session',?,?,'{}',?,?,'draft.md')",(json.dumps({'ok':True}),'1970-01-01T00:00:02+00:00',digest,digest))
        db.close()
        report(root,root/'out',lambda runtime,tid:{1:{(digest,'sim-session')}})
        row=next(x for x in read(root/'out/ledger.json') if x['submitted'])
        assert (row['http'],row['body'],row['editable'],row['ready'],row['backend'])==(1.3,1.5,1.6,None,1)
        assert row['first_pass'] is True and row['diagnosis']=='backend_ready_front_missing'
        assert len(read(root/'out/ledger.json'))==1080
        (root/'draft.md').write_bytes(b'changed')
        report(root,root/'tamper',lambda runtime,tid:{1:{(digest,'sim-session')}})
        bad=next(x for x in read(root/'tamper/ledger.json') if x['submitted'])
        assert bad['body'] is None and bad['backend'] is None and bad['observed_dom']['body']==1.5
        print('offline ledger: mock DB + browser time-line, admission/failure denominator, closest-rank checks passed')
if __name__=='__main__': test()

