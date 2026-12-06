# -*- coding: utf-8 -*-
"""S1 政策法规问答评测集：真实问答对采集器。

数据来源（全部为中国政府公开网站，静态 HTML）：
  mengyin  山东省临沂市蒙阴县人民政府「政策问答库」   http://www.mengyin.gov.cn/hd/zcwdk.htm
  lanling  山东省临沂市兰陵县人民政府「政策问答平台」 http://lanling.gov.cn/zwgk/zfzcwjk/zcwdpt.htm
  jingzhou 湖北省荆州市人民政府「E线问答（政策问答库）」 http://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/index.shtml
  shanghe  山东省济南市商河县人民政府「政策问答」       http://www.shanghe.gov.cn/gongkai/channel_63899efd375991828262edc3
  hanshan  安徽省马鞍山市含山县民政局「回应关切」       https://www.ahhs.gov.cn/xxgk/openness/detail/content/6825b33588668886038b456c.html

用法：
  python s1_collect.py            # 采集 → _s1_candidates.json（只做抓取/解析，不改字）
  python s1_collect.py --build    # 采集 + 生成 s1-eval-set-v1.jsonl + 逐字校验
  python s1_collect.py --refresh  # 忽略缓存重抓

缓存：_cache/s1/<sha1>.html
"""
import argparse
import json
import re
import sys
from pathlib import Path

from s1_util import CACHE, DIR, body_text, fetch, links

sys.stdout.reconfigure(encoding="utf-8")

OUT_CAND = DIR / "_s1_candidates.json"
OUT_JSONL = DIR / "s1-eval-set-v1.jsonl"
OUT_VERIFY = DIR / "_s1_verify.json"

STOP_LINE = re.compile(
    r"^(上一条|下一条|收藏|打印本页|关闭窗口|扫一扫在手机|相关附件下载|国内政府网站导航|"
    r"省内政府网站导航|市内政府网站导航|友情链接|国务院部门网站|各省级政府|省内地级以上市|"
    r"县、区政府|网站记事|地图导航|关于我们|网站地图|联系我们|网站声明|主办|承办|管理维护|"
    r"发表意见|扫描二维码|运维电话|不良信息举报|"
    r"版权所有|网站标识码|鲁ICP|晋ICP|鄂ICP|皖ICP|粤ICP|中华人民共和国中央人民政府|"
    r"山东省人民政府|临沂市人民政府)")


def utf8_len(s: str) -> int:
    return len(s)


def answer_cleanup(lines: list[str], question: str) -> list[str]:
    """去掉答复开头重复的「问句 / 问：问句 / 问句答：」残留。

    部分页面正文第一段把标题又问了一遍（蒙阴、河源各有一例），属页面自身排版，
    不是答案内容；剥掉的只是与问句重复的部分，答案正文一字不改。
    """
    out = list(lines)
    q = question.strip()
    for _ in range(3):
        if not out or not q:
            break
        head = out[0].strip()
        # 「问：xxx」或「问句xxx」
        for pre in ("问：", "问:", "问题：", "问题1:", "问题1："):
            if head.startswith(pre):
                head2 = head[len(pre):].strip()
                if head2.startswith(q):
                    out[0] = head2[len(q):].strip()
                    break
        if out[0].strip() == q:
            out.pop(0)
            continue
        if out[0].strip().startswith(q + "答：") or out[0].strip().startswith(q + "答:"):
            out[0] = out[0].strip()[len(q) + 2:].strip()
        elif out[0].strip() == q + "答：" or out[0].strip() == q + "答:":
            out.pop(0)
        out = [ln for ln in out if ln.strip()]
    while out and re.match(r"^答[：:]", out[0]):
        out[0] = re.sub(r"^答[：:]", "", out[0]).strip()
    return out


FOOTER_MARKS = ("国务院部门网站", "▼", "技术保障邮箱", "发表意见*",
                "扫描二维码随身看资讯", "网站纠错", "主办：", "承办：")


def clean_lines(raw: str) -> list[str]:
    lines = body_text(raw).splitlines()
    # 页脚是整行（或与正文同行的）站点导航/表单，遇到即截断，对任何站都安全
    for k, ln in enumerate(lines):
        pos = min((ln.find(m) for m in FOOTER_MARKS if m in ln), default=-1)
        if pos < 0 and ln.strip() == "发表意见":  # 含山页留言表单起始行
            pos = ln.find("发表意见")
        if pos >= 0:
            head = ln[:pos].rstrip()
            return lines[:k] + ([head] if head else [])
    return lines


SENT_END = "。！？：；」》）)"


def smart_join(lines: list[str]) -> str:
    """把多行答复合成一段：句末标点或编号/标签开头处保留换行，其余按折行拼接。

    只动空白，不改任何字符，因此 gold_answer 与网页文本「去空白后逐字一致」。
    """
    lines = [ln for ln in lines if ln.strip()]
    if not lines:
        return ""
    out = lines[0]
    for prev, cur in zip(lines, lines[1:]):
        sep = ""
        if prev and prev[-1] in SENT_END:
            sep = "\n"
        if re.match(r"^[（(]?[一二三四五六七八九十\d]{1,3}[）)、.．]|^[\u4e00-\u9fa5]{2,10}[：:]", cur):
            sep = "\n"
        out += sep + cur
    return out


def site_mengyin(refresh: bool) -> list[dict]:
    """蒙阴：详情页结构 = 标题 / 来源 / 发布时间 / 正文（问：…答：…）"""
    base = "http://www.mengyin.gov.cn"
    pages = [f"{base}/hd/zcwdk.htm"] + [f"{base}/hd/zcwdk/{n}.htm" for n in range(2, 10)]
    seen, det = set(), []
    for lp in pages:
        try:
            raw, _ = fetch(lp, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [list ERR] {lp} {exc!r}")
            continue
        for h, _t in links(raw, lp):
            m = re.search(r"/info/\d+/\d+\.htm$", h)
            if m and h not in seen:
                seen.add(h)
                det.append(h)
    print(f"    蒙阴 详情页 {len(det)}")

    out = []
    for url in det:
        try:
            raw, _ = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {exc!r}")
            continue
        lines = clean_lines(raw)
        i = next((k for k, ln in enumerate(lines) if ln.startswith("发布时间")), None)
        if i is None:
            continue
        body, stop = [], False
        for ln in lines[i + 1:]:
            if STOP_LINE.match(ln):
                stop = True
                break
            body.append(ln)
        if not body:
            continue
        org = ""
        for ln in lines[max(0, i - 3):i]:
            if ln.startswith("来源："):
                org = ln[3:].strip()
        pub = re.search(r"(\d{4}-\d{2}-\d{2})", lines[i])
        title = ""
        for ln in lines[:4]:
            if ln.endswith("-蒙阴县人民政府"):
                title = ln[: -len("-蒙阴县人民政府")].strip()
        q, ans = "", []
        for k, ln in enumerate(body):
            if ln.startswith("问："):
                q = ln[2:].strip()
                ans = body[k + 1:]
                break
        else:
            ans = body
        if not q:
            q = title
        a = answer_cleanup(ans, q)
        out.append({
            "site": "蒙阴县人民政府·政策问答库", "origin": "mengyin-zcwdk",
            "url": url, "list_url": pages[0],
            "title": title, "question": q, "answer_lines": a,
            "org": org, "pubdate": pub.group(1) if pub else "",
            "docs": [],
        })
    return out


LANLING_QPFX = re.compile(r"^(【[^】]{1,10}】)+|^政策问答[：:]|^【政策问答】|^政策问答")


def site_lanling(refresh: bool) -> list[dict]:
    """兰陵：标题即问句（前缀「政策问答：」），正文以「答：」开头。"""
    base = "http://lanling.gov.cn"
    lps = [f"{base}/zwgk/zfzcwjk/zcwdpt.htm"]
    try:
        raw, _ = fetch(lps[0], refresh=refresh)
        depts = sorted({h for h, _t in links(raw, lps[0]) if "/abmfl/" in h})
    except Exception as exc:  # noqa: BLE001
        print(f"    [list ERR] {exc!r}")
        depts = []
    lps += depts[:24]
    seen, det = set(), []
    for lp in lps:
        try:
            raw, _ = fetch(lp, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [list ERR] {lp} {exc!r}")
            continue
        for h, _t in links(raw, lp):
            if re.search(r"/info/\d+/\d+\.htm$", h) and h not in seen:
                seen.add(h)
                det.append(h)
    print(f"    兰陵 详情页 {len(det)}")

    out = []
    for url in det:
        try:
            raw, _ = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {exc!r}")
            continue
        lines = clean_lines(raw)
        title = ""
        for ln in lines[:3]:
            if ln.endswith("-兰陵县人民政府"):
                title = ln[: -len("-兰陵县人民政府")].strip()
        if not title:
            continue
        i = next((k for k, ln in enumerate(lines) if ln.startswith("发布时间：")), None)
        if i is None:
            continue
        body, cur = [], False
        for ln in lines[i + 1:]:
            if ln in ("分享", "打印", "文字大小：【大中小】"):
                cur = True
                continue
            if STOP_LINE.match(ln):
                break
            if cur:
                body.append(ln)
        if not body:
            continue
        q = LANLING_QPFX.sub("", title).strip()
        q = re.sub(r"^[：:、\s]+", "", q).strip()
        a = answer_cleanup(body, q)
        pub = re.search(r"(\d{4}-\d{2}-\d{2})", lines[i])
        out.append({
            "site": "兰陵县人民政府·政策问答平台", "origin": "lanling-zcwd",
            "url": url, "list_url": lps[0],
            "title": title, "question": q, "answer_lines": a,
            "org": "", "pubdate": pub.group(1) if pub else "",
            "docs": [],
        })
    return out


def site_jingzhou(refresh: bool) -> list[dict]:
    """荆州：标题即问句，正文为答复段落（无「问/答」标记）。"""
    base = "http://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/"
    lps = [base + "index.shtml"] + [base + f"index_{n}.shtml" for n in (1, 2, 3)]
    seen, det = set(), []
    for lp in lps:
        try:
            raw, _ = fetch(lp, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [list ERR] {lp} {exc!r}")
            continue
        for h, _t in links(raw, lp):
            if re.search(r"/exwd/\d{6}/t\d{8}_\d+\.shtml$", h) and h not in seen:
                seen.add(h)
                det.append(h)
    print(f"    荆州 详情页 {len(det)}")

    out = []
    for url in det:
        try:
            raw, _ = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {exc!r}")
            continue
        lines = clean_lines(raw)
        title = ""
        for ln in lines[:3]:
            if ln.endswith("-荆州市人民政府网"):
                title = ln[: -len("-荆州市人民政府网")].strip()
        if not title:
            continue
        i = next((k for k, ln in enumerate(lines) if ln.startswith("发布时间：")), None)
        if i is None:
            continue
        body, cur = [], False
        for ln in lines[i + 1:]:
            if ln in ("分享：", "分享", "字体大小：大中小", "来源：") or ln.startswith("字体大小"):
                cur = True
                continue
            if STOP_LINE.match(ln) or ln == "相关附件下载":
                break
            if cur:
                body.append(ln)
        # 去掉单独的「来源：」后的媒体名行（e线民生等）不成句，保留在 org
        body = [ln for ln in body if ln]
        while body and len(body[0]) <= 12 and (
                body[0].startswith("来源") or "民生" in body[0] or body[0].endswith("网")
                or body[0].startswith("荆州")):
            body.pop(0)
        if not body:
            continue
        pub = re.search(r"(\d{4}-\d{2}-\d{2})", lines[i])
        out.append({
            "site": "荆州市人民政府·E线问答", "origin": "jingzhou-exwd",
            "url": url, "list_url": lps[0],
            "title": title, "question": title, "answer_lines": answer_cleanup(body, title),
            "org": "e线民生", "pubdate": pub.group(1) if pub else "",
            "docs": [],
        })
    return out


def site_shanghe(refresh: bool) -> list[dict]:
    """商河：详情页含「问：」「答：」，并有「关联文章」指向政策原文。

    注意：该站 https 握手在本机偶发 TLSV1_ALERT_INTERNAL_ERROR，改走 http。
    """
    lp = "http://www.shanghe.gov.cn/gongkai/channel_63899efd375991828262edc3"
    try:
        raw, _ = fetch(lp, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        print(f"    [list ERR] {exc!r}")
        return []
    det = []
    for h, t in links(raw, lp):
        if "docid=" in h and t and len(t) > 10 and h not in [d[0] for d in det]:
            det.append((h, t))
    print(f"    商河 详情页 {len(det)}")

    out = []
    for url, list_title in det:
        try:
            raw, _ = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {exc!r}")
            continue
        lines = clean_lines(raw)
        i = next((k for k, ln in enumerate(lines) if ln.startswith("问：")), None)
        if i is None:
            continue
        q = lines[i][2:].strip()
        body = []
        for ln in lines[i + 1:]:
            if ln.startswith("解读机构和咨询方式") or ln.startswith("关联文章") or STOP_LINE.match(ln):
                break
            body.append(ln)
        if not body:
            continue
        a = answer_cleanup(body, q)
        pub = re.search(r"(\d{4}\.\d{2}\.\d{2})", raw)
        org = re.search(r"政策解读单位[：:]\s*([^\s<]{4,30})", raw)
        docs = []
        for m in re.finditer(r'class="doc-zcyw"[^>]*title="([^"]+)"[^>]*href="([^"]+)"', raw):
            docs.append({"title": m.group(1), "url": m.group(2)})
        out.append({
            "site": "商河县人民政府·政策问答", "origin": "shanghe-zcwd",
            "url": url, "list_url": lp,
            "title": list_title, "question": q, "answer_lines": a,
            "org": org.group(1) if org else "", "pubdate": pub.group(1).replace(".", "-") if pub else "",
            "docs": docs,
        })
    return out


def site_hanshan(refresh: bool) -> list[dict]:
    """含山：单页多组问答，正文里连续出现「问：…」「答：…」。"""
    url = "https://www.ahhs.gov.cn/xxgk/openness/detail/content/6825b33588668886038b456c.html"
    try:
        raw, _ = fetch(url, refresh=refresh)
    except Exception as exc:  # noqa: BLE001
        print(f"    [ERR] {exc!r}")
        return []
    lines = clean_lines(raw)
    start = next((k for k, ln in enumerate(lines) if ln.startswith("浏览次数")), 0)
    body = lines[start:]
    out = []
    for k, ln in enumerate(body):
        m = re.match(r"^问[：:]", ln)
        if not m:
            continue
        q = ln[2:].strip()
        ans = []
        for nxt in body[k + 1:]:
            if re.match(r"^问[：:]", nxt):
                break
            ans.append(nxt)
        a = answer_cleanup(ans, q)
        out.append({
            "site": "含山县人民政府·回应关切（县民政局）", "origin": "hanshan-hygq",
            "url": url, "list_url": url,
            "title": "县民政局回应：婚姻登记“全国通办”政策问答",
            "question": q, "answer_lines": a,
            "org": "含山县民政局", "pubdate": "2025-04-23",
            "docs": [],
        })
    return out


HEYUAN_BASE = "http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/"
MARK_Q = re.compile(r"^(?:问题\s*\d+\s*[：:]|问\s*[：:]|[一二三四五六七八九十]{1,3}、\s*)")


def site_heyuan(refresh: bool) -> list[dict]:
    """河源市自然资源局「一问一答」系列（广东 gkmlpt / 部门集约 CMS）。

    问句标记有三种：问题N: / 问： / 一、二、…；答案紧随其后以「答：」开头，
    到下一条问句标记为止。整页噪声大，只从第一处标记切起。
    """
    lps = [HEYUAN_BASE + "index.html", HEYUAN_BASE + "index_2.html"]
    det = []
    for lp in lps:
        try:
            raw, _ = fetch(lp, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [list ERR] {lp} {exc!r}")
            continue
        for h, t in links(raw, lp):
            if "post_" in h and "一问一答" in t and h not in [d[0] for d in det]:
                det.append((h, t))
    print(f"    河源 详情页 {len(det)}")

    out = []
    for url, list_title in det:
        try:
            raw, _ = fetch(url, refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [ERR] {url} {exc!r}")
            continue
        lines = clean_lines(raw)
        starts = [k for k, ln in enumerate(lines) if MARK_Q.match(ln)]
        if not starts:
            continue
        pub = re.search(r"发布日期[：:]\s*(\d{4}-\d{2}-\d{2})", raw)
        for n, k in enumerate(starts):
            q = MARK_Q.sub("", lines[k]).strip()
            end = starts[n + 1] if n + 1 < len(starts) else len(lines)
            ans = lines[k + 1:end]
            # 尾部的整页结束语（无「答：」引导）截掉
            cut = next((j for j, ln in enumerate(ans)
                        if j > 0 and re.match(r"^(下来|下一步|今后|下步)[，,]", ln)), None)
            if cut is not None:
                ans = ans[:cut]
            ans = [ln for ln in ans if not STOP_LINE.match(ln)]
            if not ans:
                continue
            a = answer_cleanup(ans, q)
            out.append({
                "site": "河源市自然资源局·一问一答", "origin": "heyuan-zrzyj",
                "url": url, "list_url": lps[0],
                "title": list_title, "question": q, "answer_lines": a,
                "org": "河源市自然资源局",
                "pubdate": pub.group(1) if pub else "",
                "docs": [],
            })
    return out


def build_docs(item: dict, refresh: bool) -> list[dict]:
    """抓「关联文章」里的政策原文全文（真实全文，抓不到就空）。"""
    docs = []
    for d in item.get("docs", [])[:1]:
        try:
            raw, _ = fetch(d["url"], refresh=refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [doc ERR] {d['url']} {exc!r}")
            continue
        lines = clean_lines(raw)
        if len(lines) < 20:
            continue
        # 去掉页头页脚：取最长连续正文块
        txt = "\n".join(ln for ln in lines if len(ln) > 10)
        if len(txt) < 400:
            continue
        docs.append({"doc_id": "doc-1", "title": d["title"], "text": txt,
                     "source": "real_public", "url": d["url"]})
    return docs


SITES = [
    ("mengyin", site_mengyin),
    ("lanling", site_lanling),
    ("jingzhou", site_jingzhou),
    ("shanghe", site_shanghe),
    ("heyuan", site_heyuan),
    ("hanshan", site_hanshan),
]


def collect(refresh: bool) -> list[dict]:
    all_items = []
    for name, fn in SITES:
        print(f"[采集] {name}")
        try:
            items = fn(refresh)
        except Exception as exc:  # noqa: BLE001
            print(f"    [FAIL] {name}: {exc!r}")
            continue
        print(f"    → {len(items)} 组问答")
        all_items.extend(items)
    OUT_CAND.write_text(json.dumps(all_items, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[写出] {OUT_CAND}  共 {len(all_items)} 组候选")
    return all_items


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--build", action="store_true")
    args = ap.parse_args()
    items = collect(args.refresh)
    ok = [it for it in items if len("".join(it["answer_lines"])) >= 80 and it["question"]]
    print(f"[统计] 答案≥80字且有问句：{len(ok)} / {len(items)}")
    from collections import Counter
    print("  按站点：", dict(Counter(it["origin"] for it in ok)))
    if args.build:
        import s1_build
        s1_build.main()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
