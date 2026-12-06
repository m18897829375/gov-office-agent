"""Read-only live observation by wave; omits all document bodies."""
import json
from collections import Counter
from pathlib import Path
from runner import HERE,read
def status():
    root=HERE/'live-results'
    rows=[]
    for p in sorted(root.rglob('launch.json'),key=lambda f:f.stat().st_mtime):
        wave=p.parent
        events=Counter()
        for f in wave.glob('*/timeline.jsonl'):
            for line in f.read_text('utf8').splitlines():
                try: events[json.loads(line)['kind']]+=1
                except ValueError:pass
        rows.append(dict(wave=wave.name,ended=(wave/'end.json').is_file(),events=events))
    return rows
if __name__=='__main__':
    rows=status()
    print(json.dumps(dict(waves=len(rows),done=sum(r['ended'] for r in rows),
                          totals=dict(sum((r['events'] for r in rows),Counter())),latest=rows[-2:])))
