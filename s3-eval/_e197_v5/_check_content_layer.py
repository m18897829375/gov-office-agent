# -*- coding: utf-8 -*-
"""内容层零改动证明：AST 级比较 v4 / v5 的内容层函数体（剥掉 docstring 与注释）。

只比较「内容层」函数（实体锁/白名单/枚举/校验/拼装辅助/恢复），体例层新增或改写的函数
（fill_opening / assemble / lint_structured / run_item / build_system）不在比较范围内——
那是 v5 的改动点，见 STYLE-DECISIONS.md §2。

用法：python _e197_v5/_check_content_layer.py    （exit 0 = 全部 AST 相同）
"""
import ast
import inspect
import sys
from pathlib import Path

DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(DIR))

import run_agent_eval_v4 as v4  # noqa: E402
import run_agent_eval_v5 as v5  # noqa: E402

CONTENT_FUNCS = [
    "cn_idx", "flat", "extract_persons", "build_whitelist", "whitelist_size",
    "whitelist_text", "load_kind_map", "resolve_kind", "ghost_orgs_in",
    "owner_case_mentions", "normalize_not_stated", "actions_deadline_hits",
    "validate_structured", "owner_sort_key_fn", "parse_structured",
    "recover_tool_call", "salvage_text",
]
CONTENT_CONSTS = ["NS_DIMS", "NS_LITERAL", "NS_PARSE_RULES", "CHECK_LIMIT",
                  "GATE_ERR", "SCHEMA_ERR", "DEDUP_WARN", "GHOST_ERR"]


def body_ast(obj) -> str:
    tree = ast.parse(inspect.getsource(obj).lstrip())
    fn = tree.body[0]
    b = fn.body
    if (b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant)
            and isinstance(b[0].value.value, str)):
        fn.body = b[1:]
    return ast.dump(tree, include_attributes=False)


def main() -> int:
    same, diff = [], []
    for f in CONTENT_FUNCS:
        (same if body_ast(getattr(v4, f)) == body_ast(getattr(v5, f)) else diff).append(f)
    const_diff = [c for c in CONTENT_CONSTS if getattr(v4, c) != getattr(v5, c)]
    print("=" * 70)
    print(f"内容层函数 AST 相同：{len(same)}/{len(CONTENT_FUNCS)}")
    if diff:
        print("  不同：" + "、".join(diff))
    print(f"内容层常量相同：{len(CONTENT_CONSTS) - len(const_diff)}/{len(CONTENT_CONSTS)}")
    if const_diff:
        print("  不同：" + "、".join(const_diff))
    ok = not diff and not const_diff
    print("结论：" + ("PASS（内容层零改动）" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
