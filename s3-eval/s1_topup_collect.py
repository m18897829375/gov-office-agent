# -*- coding: utf-8 -*-
"""S1 扩样采集器：从新增政府站点采集「政策问答」问答对（只抓取/解析，不改字）。

新增站点（均为中国政府公开网站，静态 HTML）：
  kailu     内蒙古通辽市开鲁县人民政府「政策问答库」            http://www.kailu.gov.cn/jlhd/zcwdk/
  tlsrsj    内蒙古通辽市人力资源和社会保障局「政策问答库」        https://rsj.tongliao.gov.cn/jlhd/zcwdk/
  wuxi      江苏省无锡市人民政府「一问一答」                     http://www.wuxi.gov.cn/fzlm/h5/ywyd/index.shtml
  qingdao   山东省青岛市自然资源和规划局「不动产登记一问一答」    http://zrzygh.qingdao.gov.cn/rdzt_41/ywzt_41/hqjycs/zcfgyjd/bdcgl/zcwj/ywyd/
  hefeng    湖北省恩施州鹤峰县人民政府「政策问答库」              http://www.hefeng.gov.cn/zcwd/zcwdk/
  xianfeng  湖北省恩施州咸丰县人民政府「政策问答库」              http://www.xianfeng.gov.cn/xxgk/gkml/qtzdgknr/zcwd/
  dangtu    安徽省马鞍山市当涂县人民政府「回应关切」              https://www.dangtu.gov.cn/xxgk/openness/

用法：
  python s1_topup_collect.py            # 采集 → _s1_topup_candidates.json
  python s1_topup_collect.py --refresh  # 忽略缓存重抓

约定：question / answer 全部取自页面文本，除「去空白、去栏目编号前缀」外不改一字。
"""
import argparse
import json
import re
import sys
from collections import Counter

from s1_util import DIR, body_text, fetch, links

sys.stdout.reconfigure(encoding="utf-8")

OUT_CAND = DIR / "_s1_topup_candidates.json"

FOOT = re.compile(r"^(返回首页|页面放大|页面缩小|语音播报|指读|大鼠标|打印|分享到|扫一扫|"
                  r"责任编辑|咨询电话|附件|相关文件|关于本网|站点地图|主办：|承办：|"
                  r"网站地图|运维电话|邮编：|地址：|网站标识码|不良信息举报|页面纠错|"
                  r"主办单位|承办单位|技术支持|政府网站标识码|互联网新闻信息服务许可证)")


def clean_answer(lines: list[str], question: str) -> str:
    """裁掉首尾的栏目噪声行，返回答复正文（不改字）。"""
    out = []
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if FOOT.match(s):
            break
        out.append(s)
    # 去掉答复开头重复标题的问句行 / 「答：」引导词
    while out:
        head = out[0]
        if head == question or head == question + "？":
            out.pop(0)
            continue
        m = re.match(r"^答[：:]\s*", head)
        if m:
            rest = head[m.end():].strip()
            if rest:
                out[0] = rest
            else:
                out.pop(0)
            continue
        m = re.match(r"^问[：:]", head)
        if m and question in head:
            out.pop(0)
            continue
        break
    return "\n".join(out).strip()


def pick_org(ls: list[str], default: str) -> str:
    """从「来源：/信息来源：」取发布单位（标签与值可能同行或分行）。"""
    for k, ln in enumerate(ls):
        s = ln.strip()
        for lab in ("信息来源：", "信息来源:", "来源：", "来源:"):
            if s.startswith(lab):
                val = s[len(lab):].strip()
                if not val and k + 1 < len(ls):
                    val = ls[k + 1].strip()
                if val and not val.startswith(("发布", "打印", "分享")):
                    return val
    return default


# ---------------------------------------------------------------- 通辽 CMS
# 开鲁县 / 通辽市人社局 同属通辽市政务 CMS：列表 /jlhd/zcwdk/<cat>/index[_N].html，
# 详情 /.../YYYYMM/tYYYYMMDD_ID.html，正文以「答：」起头，其后是答复段落。
TL_CMS = {
    "kailu": dict(
        origin="kailu-zcwdk",
        site="开鲁县人民政府网站·政策问答库",
        host="http://www.kailu.gov.cn",
        cats=["shbx", "ld", "jy", "hj", "cl", "sysy", "ysws", "ggsy", "shjz", "nashui", "yl"],
        org="开鲁县政策问答库",
    ),
}


def tongliao_list(cfg: dict, refresh: bool) -> list[tuple[str, str, str]]:
    """返回 [(detail_url, title, list_url)]。"""
    out, seen = [], set()
    for cat in cfg["cats"]:
        for n in range(1, 4):
            lp = (f"{cfg['host']}/jlhd/zcwdk/{cat}/index.html" if n == 1
                  else f"{cfg['host']}/jlhd/zcwdk/{cat}/index_{n}.html")
            try:
                raw, st = fetch(lp, refresh=refresh)
            except Exception as exc:  # noqa: BLE001
                print(f"    [list ERR] {lp} {repr(exc)[:60]}")
                continue
            if st != 200 or len(raw) < 3000:
                continue
            got = 0
            for h, t in links(raw, lp):
                if not re.search(r"/t\d{8}_\d+\.html$", h):
                    continue
                if h in seen or not t or len(t) < 6 or t in ("[查看详情]", "详情"):
                    continue
                seen.add(h)
                out.append((h, t, f"{cfg['host']}/jlhd/zcwdk/"))
                got += 1
            if not got:
                break
    return out


def tongliao_detail(cfg: dict, url: str, title: str, list_url: str,
                    refresh: bool) -> dict | None:
    try:
        raw, st = fetch(url, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        print(f"    [ERR] {url} {repr(exc)[:60]}")
        return None
    ls = [ln for ln in body_text(raw).splitlines() if ln.strip()]
    # 正文起点：第一处「答：」；若无，则用「问：」
    i = next((k for k, ln in enumerate(ls) if re.match(r"^答[：:]", ln)), None)
    if i is None:
        i = next((k for k, ln in enumerate(ls) if re.match(r"^问[：:]", ln)), None)
    if i is None:
        return None
    body = ls[i:]
    # 页面第二次渲染（返回首页之后）开始处截断
    cut = next((k for k, ln in enumerate(body) if ln.strip() == "返回首页"), len(body))
    body = body[:cut]
    # 一页多组「问：…答：…」时，只取标题对应的第一组
    if body and re.match(r"^答[：:]", body[0]):
        nxt = next((k for k, ln in enumerate(body[1:], 1) if re.match(r"^问[：:]", ln)), None)
        if nxt:
            body = body[:nxt]
    q = title
    flat = "".join(ls)
    m = re.search(r"(?:发布时间|发布日期)[：:]?\s*(\d{4}-\d{2}-\d{2})", flat)
    ans = clean_answer(body, q)
    if len(ans) < 60:
        return None
    return dict(origin=cfg["origin"], site=cfg["site"], url=url, list_url=list_url,
                title=title, question=q, answer=ans,
                pubdate=m.group(1) if m else "", org=pick_org(ls, cfg["org"]), docs=[])


def site_tongliao(key: str, refresh: bool) -> list[dict]:
    cfg = TL_CMS[key]
    dets = tongliao_list(cfg, refresh)
    print(f"    {key} 详情页 {len(dets)}")
    out = []
    for url, title, lp in dets:
        it = tongliao_detail(cfg, url, title, lp, refresh)
        if it:
            out.append(it)
    return out


# ---------------------------------------------------------------- 无锡
WX_LIST = "http://www.wuxi.gov.cn/fzlm/h5/ywyd/index.shtml"
WX_QMARK = re.compile(r"^(\d{1,2})\s*[.．、]\s*(.+)$")


def site_wuxi(refresh: bool) -> list[dict]:
    """无锡「一问一答」：一页多组，问句带「1.」编号，答案紧随其后。"""
    raw, _ = fetch(WX_LIST, refresh=refresh)
    dets = []
    for h, t in links(raw, WX_LIST):
        if re.search(r"/doc/20\d\d/\d\d/\d\d/\d+\.shtml$", h) and t and (h, t) not in dets:
            dets.append((h, t))
    print(f"    无锡 详情页 {len(dets)}")
    out = []
    for url, list_title in dets:
        try:
            raw2, st = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {repr(exc)[:60]}")
            continue
        ls = [ln for ln in body_text(raw2).splitlines() if ln.strip()]
        # 正文从「内容概述」之后的第一个编号问句开始
        start = next((k for k, ln in enumerate(ls) if WX_QMARK.match(ln)
                      and len(ln) > 8), None)
        if start is None:
            continue
        marks = [k for k in range(start, len(ls)) if WX_QMARK.match(ls[k])]
        pub = re.search(r"生成日期\s*(\d{4}-\d{2}-\d{2})", "".join(ls))
        # 正文末尾的「政策解读/相关附件」等栏目标题不属答复，遇到即停
        hard_end = next((k for k in range(start, len(ls))
                         if re.match(r"^(政策解读|相关附件|相关报道|关联文章|扫一扫|打印|关闭)", ls[k])),
                        len(ls))
        for n, k in enumerate(marks):
            if k >= hard_end:
                break
            end = min(marks[n + 1] if n + 1 < len(marks) else len(ls), hard_end)
            q = WX_QMARK.sub(r"\2", ls[k]).strip()
            ans = clean_answer(ls[k + 1:end], q)
            if len(ans) < 40 or len(q) < 8:
                continue
            out.append(dict(origin="wuxi-ywyd", site="无锡市人民政府网站·一问一答",
                            url=url, list_url=WX_LIST, title=list_title,
                            question=q, answer=ans,
                            pubdate=pub.group(1) if pub else "",
                            org="无锡市人民政府", docs=[]))
    return out


# ---------------------------------------------------------------- 青岛
QD_LIST = "http://zrzygh.qingdao.gov.cn/rdzt_41/ywzt_41/hqjycs/zcfgyjd/bdcgl/zcwj/ywyd/index.shtml"
QD_Q = re.compile(r"^(\d{1,2})\s*[：:]\s*(.+)$")


def site_qingdao(refresh: bool) -> list[dict]:
    """青岛自然资源和规划局「不动产登记一问一答」：一页多组「N：问句 / 答：…」。"""
    dets = []
    for lp in (QD_LIST, QD_LIST.replace("index.shtml", "index_1.shtml")):
        try:
            raw, st = fetch(lp, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [list ERR] {lp} {repr(exc)[:60]}")
            continue
        if st != 200:
            continue
        for h, t in links(raw, lp):
            if re.search(r"/ywyd/\d{6}/t\d{8}_\d+\.shtml$", h) and (h, t) not in dets:
                dets.append((h, t))
    print(f"    青岛 详情页 {len(dets)}")
    out = []
    for url, list_title in dets:
        try:
            raw2, st = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {repr(exc)[:60]}")
            continue
        ls = [ln for ln in body_text(raw2).splitlines() if ln.strip()]
        marks = [k for k, ln in enumerate(ls) if QD_Q.match(ln) and len(ln) > 10]
        if not marks:
            continue
        # 页面把同一份问答渲染两遍（PC / 移动），只取第一遍
        page_title = list_title.lstrip("•· ").strip()
        second = next((k for k in range(marks[0] + 1, len(ls))
                       if ls[k] == page_title or ls[k] == "不动产登记“一问一答”"), len(ls))
        marks = [k for k in marks if k < second]
        pub = re.search(r"发布时间[：:]\s*(\d{4}-\d{2}-\d{2})", "".join(ls))
        for n, k in enumerate(marks):
            end = marks[n + 1] if n + 1 < len(marks) else second
            q = QD_Q.sub(r"\2", ls[k]).strip()
            ans = clean_answer(ls[k + 1:end], q)
            if len(ans) < 40:
                continue
            out.append(dict(origin="qingdao-zrzygh", site="青岛市自然资源和规划局·不动产登记一问一答",
                            url=url, list_url=QD_LIST, title=list_title,
                            question=q, answer=ans,
                            pubdate=pub.group(1) if pub else "",
                            org=pick_org(ls, "青岛市自然资源和规划局"), docs=[]))
    return out


# ---------------------------------------------------------------- 恩施（鹤峰 / 咸丰）
ENS = {
    "hefeng": dict(
        origin="hefeng-zcwdk", site="鹤峰县人民政府网站·政策问答库",
        host="http://www.hefeng.gov.cn/zcwd/zcwdk/",
        depts=["hfxrlzyhshbzj", "hfxmzj", "hfxylbzj", "hfxzfhcxjsj", "hfxjyj"],
        org="鹤峰县人民政府", list_url="http://www.hefeng.gov.cn/zcwd/zcwdk/",
    ),
    "xianfeng": dict(
        origin="xianfeng-zcwdk", site="咸丰县人民政府网站·政策问答库",
        host="http://www.xianfeng.gov.cn/xxgk/gkml/qtzdgknr/zcwd/",
        depts=["xrsj", "xmzj", "xylbzj", "xzfhcxjsj", "xjyj"],
        org="咸丰县人民政府", list_url="http://www.xianfeng.gov.cn/xxgk/gkml/qtzdgknr/zcwd/",
    ),
}


def site_enshi(key: str, refresh: bool) -> list[dict]:
    cfg = ENS[key]
    dets, seen = [], set()
    for d in cfg["depts"]:
        lp = f"{cfg['host']}{d}/"
        try:
            raw, st = fetch(lp, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [list ERR] {lp} {repr(exc)[:60]}")
            continue
        if st != 200:
            continue
        for h, t in links(raw, lp):
            if re.search(r"/t\d{8}_\d+\.shtml$", h) and h not in seen and t and len(t) > 6:
                seen.add(h)
                dets.append((h, t, lp))
    print(f"    {key} 详情页 {len(dets)}")
    out = []
    for url, list_title, lp in dets:
        try:
            raw2, st = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {repr(exc)[:60]}")
            continue
        ls = [ln for ln in body_text(raw2).splitlines() if ln.strip()]
        i = next((k for k, ln in enumerate(ls) if ln.startswith("来源：")), None)
        if i is None:
            i = next((k for k, ln in enumerate(ls) if ln.startswith("发布时间")), None)
        if i is None:
            continue
        body = []
        for ln in ls[i + 1:]:
            s = ln.strip()
            if s in ("作者：", "字体：加大 减小") or s.startswith("字体："):
                continue
            if FOOT.match(s) or s.startswith("咨询电话") or s.startswith("责任编辑"):
                break
            body.append(s)
        ans = clean_answer(body, list_title)
        if len(ans) < 60:
            continue
        pub = re.search(r"发布时间[：:]\s*(\d{4}-\d{2}-\d{2})", "".join(ls))
        out.append(dict(origin=cfg["origin"], site=cfg["site"], url=url, list_url=cfg["list_url"],
                        title=list_title, question=list_title, answer=ans,
                        pubdate=pub.group(1) if pub else "", org=pick_org(ls, cfg["org"]), docs=[]))
    return out


SITES = [
    ("kailu", lambda r: site_tongliao("kailu", r)),
    ("wuxi", site_wuxi),
    ("qingdao", site_qingdao),
    ("hefeng", lambda r: site_enshi("hefeng", r)),
    ("xianfeng", lambda r: site_enshi("xianfeng", r)),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    all_items = []
    for name, fn in SITES:
        print(f"[采集] {name}")
        try:
            items = fn(args.refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [FAIL] {name}: {repr(exc)[:100]}")
            items = []
        print(f"    → {len(items)} 组问答")
        all_items.extend(items)
    OUT_CAND.write_text(json.dumps(all_items, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[写出] {OUT_CAND}  共 {len(all_items)} 组候选")
    print("  按站点：", dict(Counter(it["origin"] for it in all_items)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
