from pathlib import Path
import sys
out=Path(__file__).resolve().parent
exp=out.parents[1]/'_s2repair_20261205/entryfix-20261206'
source=exp/'semantic_final.py'
script=source.read_text(encoding='utf8')
script=script.replace('h=root/version/"harness-v1"',f'h=Path({str(out/"candidate/harness-v1")!r})')
script=script.replace('(root/"qa"/version/"semantic.json")', f'Path({str(out/"archived-regression.json")!r})')
sys.argv=[str(source),'D-debug4']
exec(compile(script,str(source),'exec'),{'__file__':str(source),'__name__':'__main__'})
