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

def run(with_output: bool, scenario: str):
    tmp = Path(tempfile.mkdtemp())
    rt = build_runtime(tmp/'brt', clock=FakeClock(datetime.datetime(2026,11,27,9,0,0)), ids=SeqIdGen(), policy_path=SCENARIO_POLICY)
    client = make_client(rt, scenario_options=ScenarioOptions(generator=FixtureGenerator()))
    data = fixture(f'{scenario.lower()}_demo.json')
    out = (validators.validate_s3 if scenario=='S3' else validators.validate_s1)(dict(data['input']), dict(data['sample_output']), model_raw='', request_id='x')
    tid = open_task(client, scenario=scenario, input_data=data['input'], idem='open-'+scenario)
    body = {'content': out.get('minutes_md') or out.get('answer_md'), 'revision': 2, 'source': 'generated', 'assemble': True}
    if with_output: body['output'] = out
    resp = client.post(f'/v1/scenarios/tasks/{tid}/drafts', json=body, headers={'Authorization': 'Bearer clerk-key'})
    print(scenario, 'with_output=', with_output, '->', resp.status_code, resp.text[:300])
    rt.close()

run(False, 'S3')
run(True, 'S3')
