"""Compare pytest's printed nodeids to E234, independently of the JUnit classname map."""
import json
from pathlib import Path
import re
import sys

qa=Path(__file__).resolve().parent
root=qa.parent.parents[1]
reference=root/'_s2repair_20261205/entryfix-20261206/qa/release-formal/D-debug4/locked-window-1'
def failures(directory):
    text=(directory/'pytest.log').read_text('utf8',errors='replace')
    return sorted(set(re.findall(r'^FAILED\s+([^\s]+::[^\s]+)',text,re.MULTILINE)))
out=qa/sys.argv[1]
old,new=failures(reference),failures(out)
data=dict(e234=old,current=new,extra=sorted(set(new)-set(old)),missing=sorted(set(old)-set(new)))
(out/'pytest-nodeids-vs-e234.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')
print(f'E234 failed {len(old)}; current failed {len(new)}; extra {data["extra"]}; missing {data["missing"]}')
