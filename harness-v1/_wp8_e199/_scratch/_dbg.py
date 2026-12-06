import sys, json
from pathlib import Path
ROOT = Path('.').resolve()
for p in (ROOT, ROOT/'src', ROOT/'tests'):
    sys.path.insert(0, str(p))
import pytest  # noqa
from api_helpers import bearer
from test_business_mcp import fixture, open_task
from scenarios import validators
sys.path.insert(0,'tests')
# build manually
from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock
from gov_harness.ids import SeqIdGen
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator
from api.scenarios import ScenarioOptions
from api_helpers import make_client
import tempfile, datetime
tmp = Path(tempfile.mkdtemp())
rt = build_runtime(tmp/'brt', clock=FakeClock(datetime.datetime(2026,11,27,9,0,0)), ids=SeqIdGen(), policy_path=SCENARIO_POLICY)
client = make_client(rt, scenario_options=ScenarioOptions(generator=FixtureGenerator()))
from test_business_mcp import load_server
mod = load_server()
mod.set_http_client(client)
data = fixture('s1_demo.json')
out = validators.validate_s1(dict(data['input']), dict(data['sample_output']), model_raw='', request_id='x')
tid = open_task(client, scenario='S1', input_data=data['input'], idem='open-s1')
r = mod.biz_revision_revise(task_id=tid, content=out['answer_md'], new_revision=2, assemble=True, output=out, _dsh={'session_id':'s','call_id':'c'})
print(json.dumps(r, ensure_ascii=False, indent=2)[:3000])
mod.set_http_client(None); rt.close()
