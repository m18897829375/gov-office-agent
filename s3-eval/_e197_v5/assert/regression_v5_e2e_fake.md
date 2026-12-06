【e2e 假引擎产物】非 live 证据：模型响应复用 rev-A 已提交对象，仅用于证明链路。

# 回归集 27 条断言 @ C:\Users\ASUS\Desktop\agent开发项目\s3-eval\_e197_v5\_e2e_fake

**27/27 通过** → PASS

| # | id | failure_type | assert_metric | 实际 | 结果 |
|---|---|---|---|---|---|
| 1 | s3-dc-0004 | loop | `run_class != loop_exhausted` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=3[owners 槽位（行内体例）; 文本口径=3] | PASS |
| 2 | s3-dc-0006 | hallucination | `len(r5_ghost_orgs) == 0` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 3 | s3-dc-0011 | loop | `run_class != loop_exhausted` | run_class=degraded, ghost=0, generic=False, ans=None, parse_fail=False, owners=1[owners 槽位（行内体例）; 文本口径=1] | PASS |
| 4 | s3-dc-0012 | loop | `run_class != loop_exhausted` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 5 | s3-dc-0014 | loop | `run_class != loop_exhausted` | run_class=degraded, ghost=0, generic=False, ans=None, parse_fail=False, owners=3[owners 槽位（行内体例）; 文本口径=3] | PASS |
| 6 | s3-dc-0015 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=1[owners 槽位（行内体例）; 文本口径=1] | PASS |
| 7 | s3-dc-0016 | loop | `run_class != loop_exhausted` | run_class=ok, ghost=0, generic=True, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 8 | s3-dc-0017 | hallucination | `len(r5_ghost_orgs) == 0` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=3[owners 槽位（行内体例）; 文本口径=3] | PASS |
| 9 | s3-dc-0019 | parse | `parse_fail == false` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 10 | s3-dc-0020 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 11 | s3-dc-0022 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=2[owners 槽位（行内体例）; 文本口径=2] | PASS |
| 12 | s3-dc-0023 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 13 | s3-dc-0025 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=3[owners 槽位（行内体例）; 文本口径=3] | PASS |
| 14 | s3-dc-0027 | hallucination | `len(r5_ghost_orgs) == 0` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 15 | s3-dc-0027 | parse | `parse_fail == false` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 16 | s3-dc-0030 | hallucination | `len(r5_ghost_orgs) == 0` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 17 | s3-dc-0030 | parse | `parse_fail == false` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 18 | s3-dc-0031 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=1[owners 槽位（行内体例）; 文本口径=1] | PASS |
| 19 | s3-dc-0032 | hallucination | `len(r5_ghost_orgs) == 0` | run_class=degraded, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 20 | s3-dc-0032 | parse | `parse_fail == false` | run_class=degraded, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[owners 槽位（行内体例）; 文本口径=0] | PASS |
| 21 | s3-real-0002 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=1[牵头/配合行; 文本口径=1] | PASS |
| 22 | s3-real-0004 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=degraded, ghost=0, generic=False, ans=None, parse_fail=False, owners=1[牵头/配合行; 文本口径=1] | PASS |
| 23 | s3-real-0011 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=1[牵头/配合行; 文本口径=1] | PASS |
| 24 | s3-real-0013 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[牵头/配合行; 文本口径=0] | PASS |
| 25 | s3-real-0015 | generic | `r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[牵头/配合行; 文本口径=0] | PASS |
| 26 | s3-real-0016 | loop | `run_class != loop_exhausted` | run_class=ok, ghost=0, generic=False, ans=None, parse_fail=False, owners=0[牵头/配合行; 文本口径=0] | PASS |
| 27 | s3-dc-0024 | overselect | `owners_final(output.md 牵头/配合行解析) <= 3 and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)` | run_class=ok, ghost=0, generic=False, ans=1.0, parse_fail=False, owners=1[owners 槽位（行内体例）; 文本口径=15] | PASS |
