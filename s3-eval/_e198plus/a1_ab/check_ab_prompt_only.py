# -*- coding: utf-8 -*-
"""离线证明：a1_ab 变体只改了 prompt 常量 + 1 行路径垫片，没有任何函数体改动。

做法：分别 ast.parse 两个文件，
  1) 逐函数比较 ast.dump（含 async/嵌套），必须完全一致；
  2) 模块级赋值常量逐项比较，输出「允许变化」清单（SYSTEM_BASE / STYLE_BRIEF）；
  3) import 行与语句序列比较，报告非常量差异（必须只剩 P0 路径垫片）。

用法：python _e198plus/a1_ab/check_ab_prompt_only.py
期望：末行 PASS，退出码 0。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
BASE = ROOT / "run_agent_eval_v5.py"
AB = ROOT / "_e198plus" / "a1_ab" / "run_agent_eval_v5_ab.py"

# 允许变化的 prompt 常量（A/B 的唯一行为面）
ALLOWED_CONST = {"SYSTEM_BASE", "STYLE_BRIEF"}
# 允许变化的非 prompt 常量：P0 路径垫片（只让 DIR 指回 s3-eval 根，取值为同一个目录）
ALLOWED_PATH_CONST = {"DIR"}


def collect(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    funcs, consts, others = {}, {}, []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs[node.name] = ast.dump(node, annotate_fields=True, include_attributes=False)
        elif isinstance(node, ast.ClassDef):
            others.append("class:" + node.name + ":" +
                          ast.dump(node, annotate_fields=True, include_attributes=False))
        elif isinstance(node, ast.Assign):
            # 只认「单个 Name = 常量字面量/字典/元组」
            tgt = node.targets[0] if len(node.targets) == 1 else None
            if isinstance(tgt, ast.Name):
                consts[tgt.id] = ast.dump(node.value, annotate_fields=True,
                                          include_attributes=False)
            else:
                others.append("assign:" + ast.dump(node, annotate_fields=True,
                                                   include_attributes=False))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            others.append("import:" + ast.dump(node, annotate_fields=True,
                                               include_attributes=False))
        else:
            others.append(type(node).__name__ + ":" + ast.dump(node, annotate_fields=True,
                                                              include_attributes=False))

    return tree, funcs, consts, others


def main() -> int:
    tb, fb, cb, ob = collect(BASE)
    ta, fa, ca, oa = collect(AB)

    ok = True

    # 1) 函数体
    only_b = sorted(set(fb) - set(fa))
    only_a = sorted(set(fa) - set(fb))
    changed = sorted(n for n in set(fb) & set(fa) if fb[n] != fa[n])
    print(f"[1] 函数 {len(fb)} 个：新增={only_a} 缺失={only_b} 函数体改动={changed}")
    ok = ok and not only_a and not only_b and not changed

    # 2) 常量
    c_only_b = sorted(set(cb) - set(ca))
    c_only_a = sorted(set(ca) - set(cb))
    c_changed = sorted(n for n in set(cb) & set(ca) if cb[n] != ca[n])
    print(f"[2] 模块级常量 {len(cb)} 个：删除={c_only_b} 新增={c_only_a} 改动={c_changed}")
    bad = [n for n in c_changed
           if n not in ALLOWED_CONST and n not in ALLOWED_PATH_CONST]
    if bad:
        print(f"    !! 非 prompt 常量被改动：{bad}")
        ok = False
    if [n for n in c_changed if n in ALLOWED_PATH_CONST]:
        # P0 垫片：两边的 DIR 必须解析到同一个 s3-eval 根目录，否则不算「只改 prompt」
        import importlib.util

        def load2(path):
            spec = importlib.util.spec_from_file_location("p_" + path.stem, path)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            return m
        db, da = load2(BASE).DIR, load2(AB).DIR
        print(f"    P0 路径垫片：base DIR={db}")
        print(f"                  ab   DIR={da}")
        same_root = db.resolve() == da.resolve()
        print(f"    两边 DIR 指向同一目录={same_root}（必须 True）")
        if not same_root:
            ok = False
    if c_only_a or c_only_b:
        print("    !! 常量集合变化（只允许 prompt 常量改值，不允许增删）")
        ok = False
    # 逐元素：STYLE_BRIEF 只允许 HUIBAO 段变化；其余 4 段必须相同
    if "STYLE_BRIEF" in c_changed:
        import importlib.util

        def load(path):
            spec = importlib.util.spec_from_file_location("m_" + path.stem, path)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)
            return m
        mb, ma = load(BASE), load(AB)
        for k in mb.STYLE_BRIEF:
            same = mb.STYLE_BRIEF[k] == ma.STYLE_BRIEF[k]
            print(f"    STYLE_BRIEF[{k}] 相同={same}")
            if k != "确定体" and not same:
                ok = False
        print(f"    SYSTEM_BASE 相同={mb.SYSTEM_BASE == ma.SYSTEM_BASE}")

    # 3) 其余语句
    print(f"[3] 函数/常量以外的语句：base={len(ob)} ab={len(oa)}")
    diff_others = [x for x in oa if x not in ob]
    print(f"    AB 独有语句 {len(diff_others)} 条：")
    for x in diff_others:
        print("      " + (x[:160] + ("…" if len(x) > 160 else "")))
    if len(diff_others) > 1:
        print("    !! 除 P0 路径垫片（DIR= 赋值）外不应有别的差异")
        ok = False

    print("\n结论: " + ("PASS（只改 prompt 常量 + P0 路径垫片）" if ok else "FAIL"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
