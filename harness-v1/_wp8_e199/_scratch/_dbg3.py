import sys, json, tempfile, datetime
from pathlib import Path
ROOT = Path('.').resolve()
for p in (ROOT, ROOT/'src', ROOT/'tests'):
    sys.path.insert(0, str(p))
from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator
from api.scenarios import ScenarioOptions
from api_helpers import make_client
from scenarios import validators
from test_business_mcp import fixture, open_task

tmp = Path(tempfile.mkdtemp())
rt = build_runtime(tmp/'brt', clock=FakeClock(datetime.datetime(2026,11,27,9,0,0)), ids=SeqIdGen(), policy_path=SCENARIO_POLICY)
client = make_client(rt, scenario_options=ScenarioOptions(generator=FixtureGenerator()))
data = fixture('s1_demo.json')
out = validators.validate_s1(dict(data['input']), dict(data['sample_output']), model_raw='', request_id='x')
tid = open_task(client, scenario='S1', input_data=data['input'], idem='open-s1')
resp = client.post(f'/v1/scenarios/tasks/{tid}/drafts', json={'content': out['answer_md'], 'revision': 2, 'source': 'revised', 'assemble': True, 'output': out}, headers={'Authorization': 'Bearer clerk-key'})
print('status', resp.status_code)
print(resp.text[:800])
print('--- audit rows mentioning fail/execution ---')
for f in ['audit.jsonl']:
    p = tmp/'brt'/f
    if p.is_file():
        for line in p.read_text(encoding='utf-8').splitlines():
            if 'execution_failed' in line or 'error' in line:
                print(line[:1200])
print('--- trajectory ---')
p = tmp/'brt'/'trajectory.ndjson'
if p.is_file():
    for line in p.read_text(encoding='utf-8').splitlines():
        if 'error' in line or 'execution_failed' in line:
            print(line[:1200])
rt.close()
