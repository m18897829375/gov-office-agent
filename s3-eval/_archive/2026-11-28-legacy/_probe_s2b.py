# -*- coding: utf-8 -*-
"""探针 2：定位 listVO 实际位置。"""
import json
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
API = ("https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_gw&q=&timetype=timeqb"
       "&sort=pubtime&sortType=1&p=1&n=50&type=gwyzcwjk")


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read()


d = json.loads(get(API).decode("utf-8", "ignore"))


def walk(o, path="", depth=0):
    if depth > 3:
        return
    if isinstance(o, dict):
        for k, v in o.items():
            p = f"{path}.{k}"
            if isinstance(v, (dict, list)):
                n = len(v)
                print(f"  {p} : {type(v).__name__}[{n}]")
                walk(v, p, depth + 1)
            else:
                s = repr(v)[:90]
                print(f"  {p} = {s}")
    elif isinstance(o, list):
        if o:
            print(f"  {path}[0] : {type(o[0]).__name__}")
            walk(o[0], p2 := f"{path}[0]", depth + 1)


walk(d)
