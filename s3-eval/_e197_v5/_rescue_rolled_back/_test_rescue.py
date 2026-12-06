# -*- coding: utf-8 -*-
"""recover_tool_call 救援单测（只读工具才救援；写工具一律不救援）。

四类用例（lead 要求）：
  P1 nesting           嵌套 JSON 的完整 <tool_call>
  P2 missing_close     缺 `</tool_call>` 闭合标签但 JSON 完整
  P3 truncation        截断 JSON（只读工具）→ 补闭合后成功
  N1 write_tool        写工具（submit_minutes）截断 → **不救援**
  N2 check_draft       check_draft 截断（rev-C 实际踩到的形态）→ **不救援**
  N3 readonly_ok       只读工具正常完整调用不受影响

用法：python _e197_v5/_test_rescue.py   （exit 0 = 全 PASS）
"""
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

from run_agent_eval_v5 import is_readonly_tool, recover_tool_call  # noqa: E402

CASES = [
    ("P1 nesting", '<tool_call>{"name": "list_materials", "arguments": '
                   '{"filter": {"tags": ["a", "b"], "nested": {"x": 1}}}}</tool_call>',
     True, "list_materials"),
    ("P2 missing_close", '<tool_call>{"name": "read_material", "arguments": {}}',
     True, "read_material"),
    ("P3 truncation", '<tool_call>{"name": "read_material", "arguments": '
                      '{"q": {"a": [1, 2', True, "read_material"),
    ("N1 write_tool", '<tool_call>{"name": "submit_minutes", "arguments": '
                      '{"decision": "会议确定，原则同意', False, None),
    ("N2 check_draft", '<tool_call>\n{"name": "check_draft", "arguments": '
                       '{"draft": "{\\"decision\\":\\"会议听取了中共中央政治局关于当前经济',
     False, None),
    ("N3 readonly_ok", '<tool_call>{"name": "read_material", "arguments": {}}</tool_call>',
     True, "read_material"),
]


def main() -> int:
    print("=" * 74)
    print("recover_tool_call 单测（只读救援 / 写工具不救援）")
    ok_all = True
    for name, text, want_hit, want_name in CASES:
        rec = recover_tool_call(text)
        hit = rec is not None
        good = (hit == want_hit) and (not hit or rec.get("name") == want_name)
        ok_all = ok_all and good
        extra = ""
        if hit and rec.get("_rescue"):
            extra = f" rescue={{rule:{rec['_rescue'].get('rule')}, " \
                    f"at:{rec['_rescue'].get('truncated_at')}, " \
                    f"repaired:{rec['_rescue'].get('repaired')}}}"
        print(f"  [{'PASS' if good else 'FAIL'}] {name}: hit={hit} "
              f"name={rec.get('name') if hit else None}{extra}")
    # 只读判定
    checks = [("read_material", True), ("list_x", True), ("get_y", True),
              ("task_status", True), ("check_draft", False), ("submit_minutes", False)]
    for tool, want in checks:
        got = is_readonly_tool(tool)
        good = got == want
        ok_all = ok_all and good
        print(f"  [{'PASS' if good else 'FAIL'}] is_readonly_tool({tool}) == {want}")
    print("-" * 74)
    print("结论: " + ("PASS" if ok_all else "FAIL"))
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
