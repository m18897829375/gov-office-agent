"""Freeze the independent library task and original source before any generation."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import httpx
from bs4 import BeautifulSoup
root=Path(__file__).resolve().parent/"holdout"/"library-01"
root.mkdir(parents=True,exist_ok=False)
url="https://www.nlc.cn/web/dzzn/dsb_zkxz/index.shtml"
r=httpx.get(url,follow_redirects=True,timeout=15)
r.raise_for_status()
(root/"source.html").write_bytes(r.content)
s=BeautifulSoup(r.content,"html.parser",from_encoding="utf8")
excerpt=next(t for t in s.stripped_strings if t.startswith("读者卡丢失须到"))
title="赴国家图书馆研学行前说明任务单"
brief="本案为内部演练。演练县文化服务中心办公室请各研学服务点于2026年12月22日前，在行前说明中向参加国家图书馆研学的读者介绍读者卡遗失的办理方式。此为国家图书馆办证规则，仅适用于该馆。内部联络为演练活动岗、内线817。无需报表或额外材料。"
data={"doc_type":"通知","elements":{"issuing_agency":"演练县文化服务中心办公室","main_recipient":"各研学服务点","subject":"开展国家图书馆研学读者卡挂失办理行前说明","basis":[title],"deadline":"2026年12月22日前","contact":{"name":"演练活动岗","phone":"内线817"}},"references":[{"doc_id":"ref-001","title":title,"text":brief+"\n国家图书馆《办证须知》原文节选：\n"+excerpt}]}
def save(name,obj):(root/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
save("input.json",data)
save("sources.json",{"cohort":"frozen_independent_holdout","url":url,"original":excerpt,"brief":brief,"source_sha256":hashlib.sha256(r.content).hexdigest(),"input_sha256":hashlib.sha256((root/"input.json").read_bytes()).hexdigest(),"frozen_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"predetermined_check":["工作台点击到送审稿首次显示不超过180秒","格式、依据、日期及联系方式与材料相符","挂失、解挂和补办不得改变证件、费用、地点和适用场馆，不得另加期限或义务","一次初稿作为留出成绩，修订另计"]})

