import asyncio,json,time,sqlite3,msvcrt
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from playwright.async_api import async_playwright
from drive_live import DEP,workbench
from runner import HERE,read,save,prepare,verify_route,frozen
def pacer_jobs(since):
    db=Path.home()/'Desktop/workspace/pacer/pacer.db'
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c:
        c.row_factory=sqlite3.Row
        return [dict(r) for r in c.execute('select request_id,status,enqueue_ts,release_ts,done_ts,path from tasks where enqueue_ts>=? order by enqueue_ts',(since,))]
async def main():
    lock=(DEP/'21641-campaign.lock').open('a+b')
    lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    folder=HERE/'calibration'/str(time.time_ns());folder.mkdir(parents=True)
    work=workbench('calibration-A','A',3409)
    prep=read(work/'prepared.json')
    verify_route(prep)
    _,materials=frozen()
    async with async_playwright() as p:
        b=await p.chromium.launch(channel='msedge',args=['--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows'])
        op=await prepare(b,'http://127.0.0.1:3409/',materials['diag-20'],folder/'case')
        verify_route(prep)
        while True:
            sample=json.loads((HERE.parent/'field-infra/samples.jsonl').read_text('utf8').splitlines()[-1])
            if sample.get('ok') and sample.get('idle_s',0)>120 and (datetime.now(timezone.utc)-datetime.fromisoformat(sample['utc'])).total_seconds()<10:break
            await asyncio.sleep(1)
        start=time.time();save(folder/'start.json',dict(at=start,independent_window=sample,prepared=str(work)))
        await op()
        await b.close()
    jobs=pacer_jobs(start)
    save(folder/'pacer-jobs.json',jobs)
    timeline=[json.loads(s) for s in (folder/'case/timeline.jsonl').read_text('utf8').splitlines()]
    print(folder,[(e['kind'],e.get('status'),e.get('task_id')) for e in timeline],'pacer jobs',len(jobs),flush=True)
if __name__=='__main__': asyncio.run(main())
