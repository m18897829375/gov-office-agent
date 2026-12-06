from pathlib import Path
r=Path(__file__).resolve().parent
p=r/'candidate/harness-v1/scenarios/s2_handoff.py'
s=p.read_text('utf8').replace('_RECORD_INTRO = re.compile(r"^(?:本次|本事项)办理记录(?:载明|显示|记载)$")','_RECORD_INTRO = re.compile(r"^(?:本次|此次|本事项)(?:办理)?记录(?:载明|显示|记载)$")')
a='''            subjects = re.findall(r"(?:^|[。；;\\n])\\s*(?:事项(?:名称)?|办理事项)[：:]([^。；;\\n]+)",body)
            if any(subject.strip()!=elements.get("subject") for subject in subjects):
                continue
'''
assert s.count(a)==1
s=s.replace(a,'')
b='        if (_RECORD_CAVEAT.search(body) or re.search(r"本记录(?:已)?(?:撤销|作废|失效)|历史样稿|仅供参考",body)'
assert s.count(b)==1
s=s.replace(b,'''        subjects = re.findall(r"(?:^|[。；;\\n])\\s*(?:事项(?:名称)?|办理事项)[：:]([^。；;\\n]+)",body)
        if any(subject.strip()!=elements.get("subject") for subject in subjects):
            continue
        if (_RECORD_CAVEAT.search(body) or re.search(r"本记录(?:已)?(?:撤销|作废|失效)|历史(?:样稿|记录|办理记录)|仅供参考",body)''')
p.write_bytes(s.encode())
