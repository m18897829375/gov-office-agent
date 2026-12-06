from pathlib import Path
import json
r=Path(__file__).resolve().parent
p=r/'cases.json'
cases=json.loads(p.read_bytes())
cases.extend([
    ['future suggestion','本次办理记录','值班室已登记结果','建议办公室予以确认',True],
    ['recommendation plus factual assertion','本次办理记录','值班室已登记结果','建议办公室予以确认，登记结果已经由办公室完成复核',False],
    ['two actors same sentence','本次办理记录','资料组已登记结果','资料组已登记结果，办公室予以确认',False],
    ['two confirmed claims','本次办理记录','资料组已登记结果，办公室予以确认','资料组已登记结果，办公室予以确认',True]])
p.write_text(json.dumps(cases,ensure_ascii=False,indent=2),'utf8')
