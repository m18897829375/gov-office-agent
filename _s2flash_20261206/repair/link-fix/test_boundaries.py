import io,json,multiprocessing as mp,os,time
from pathlib import Path
import pytest
from contention import module
r=Path(__file__).resolve().parent
server=module(r/'candidate/harness-v1/mcp/business_server.py')
def append():
    return server.append_link(tool='biz_draft_write',idempotency_key='t:1',digest='x',http_request_id='req-1',http_status=200,dsh=None)
def owner(p,ready):
    with server._links_lock(Path(p)):
        ready.set()
        time.sleep(50)
def test_owner_dies(tmp_path,monkeypatch):
    p=tmp_path/'links'
    monkeypatch.setenv('BIZ_LINKS_PATH',str(p))
    ctx=mp.get_context('spawn'); ready=ctx.Event()
    proc=ctx.Process(target=owner,args=(str(p),ready));proc.start()
    try:
        assert ready.wait(30)
        with server.kernel_file_lock(p.with_name('links.lock'),wait=False) as acquired:
            assert not acquired
    finally:
        proc.terminate();proc.join(10)
    append()
    assert len(server.read_links())==1

def test_torn_history_refused(tmp_path,monkeypatch):
    p=tmp_path/'links'
    monkeypatch.setenv('BIZ_LINKS_PATH',str(p))
    p.write_bytes(b'{"partial"')
    with pytest.raises(ValueError):append()
    assert p.read_bytes()==b'{"partial"'
    with pytest.raises(ValueError):server.read_links()

def test_partial_write_rollback(tmp_path,monkeypatch):
    p=tmp_path/'links';monkeypatch.setenv('BIZ_LINKS_PATH',str(p));append()
    before=p.read_bytes()
    original=Path.open
    class Short:
        def __init__(self,fh):self.fh=fh
        def __getattr__(self,key):return getattr(self.fh,key)
        def __enter__(self):return self
        def __exit__(self,*args):self.fh.close()
        def write(self,line):return self.fh.write(line[:10])
    def short(path,*args,**kwargs):
        fh=original(path,*args,**kwargs)
        return Short(fh) if path==p and args[0]=='a+b' else fh
    with monkeypatch.context() as patch:
        patch.setattr(Path,'open',short)
        with pytest.raises(OSError):append()
    assert p.read_bytes()==before
    append()
    assert len(server.read_links())==2
