# G7 导出件标识抽样（20 份）

- 生成时间：2026-11-30T21:48:33
- 总体：`harness-v1/**/artifacts/<task>/r<NNNN>/(draft|final).md` 共 **341** 份（逐份见 `population.txt`）
- 抽样方法：`random.Random(20261130).sample(总体, 20)`，种子固定可复算
- 标识三层：①首行显式声明 ②文末标识块（任务/版本/复核人/摘要）③零宽水印（编码正文 sha256 前 16 位）
- **标识齐全：20/20（100%）**

| # | 源 run | 任务 | 版本 | 文件 | 源 sha256 | 导出件 | 显式声明 | 文末标识块 | 零宽水印 | 正文摘要一致 | 标识齐全 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `runs/e2e/c5-mock-001/runtime` | task-0002 | r0001 | draft.md | `b8b95d81e1d4` | `01/task-0002-r0001-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 2 | `runs/e2e/lead-verify/20261130T184810/runtime` | task-0004 | r0003 | draft.md | `9b948ae963dc` | `02/task-0004-r0003-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 3 | `_wp2_e193/join/B-heuristic/runtime` | task-0004 | r0002 | draft.md | `46acbb8658fd` | `03/task-0004-r0002-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 4 | `runs/e2e/d3-dsh-001/runtime` | task-0004 | r0001 | draft.md | `f010c6a4c198` | `04/task-0004-r0001-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 5 | `runs/e2e/d3-final-check/runtime` | task-0002 | r0002 | draft.md | `2826239198d2` | `05/task-0002-r0002-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 6 | `runs/e2e/d1-real-001/runtime` | task-0002 | r0001 | draft.md | `3e4c2a6befcb` | `06/task-0002-r0001-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 7 | `_wp8_e199/failure-e199-dsh-01-run2-s3-output-reject/runtime` | task-0001 | r0002 | draft.md | `35cda137f6d0` | `07/task-0001-r0002-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 8 | `runs/web-v1` | task-0003 | r0012 | draft.md | `92f6f828a912` | `08/task-0003-r0012-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 9 | `runs/web-v1` | task-0003 | r0009 | draft.md | `92f6f828a912` | `09/task-0003-r0009-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 10 | `runs/web-v1` | task-0002 | r0001 | final.md | `03fd69d70918` | `10/task-0002-r0001-final.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 11 | `runs/e2e/c5-mock-002/runtime` | task-0004 | r0001 | draft.md | `9b948ae963dc` | `11/task-0004-r0001-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 12 | `runs/e2e/d1-real-001/runtime` | task-0004 | r0003 | draft.md | `eb3af850e8bb` | `12/task-0004-r0003-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 13 | `_wp2_e193/demo-run` | task-0001 | r0001 | draft.md | `f6fbd55ef8dd` | `13/task-0001-r0001-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 14 | `runs/e2e/c5-real-003/runtime` | task-0001 | r0002 | draft.md | `6147e1faa05c` | `14/task-0001-r0002-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 15 | `_wp8_e199/failure-e199-dsh-01-run4-validation-none/runtime` | task-0001 | r0002 | final.md | `cdac6c4ae226` | `15/task-0001-r0002-final.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 16 | `runs/web-v1` | task-0003 | r0005 | draft.md | `92f6f828a912` | `16/task-0003-r0005-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 17 | `runs/e2e/chk-dsh-01/runtime` | task-0002 | r0002 | final.md | `7ae20b610baf` | `17/task-0002-r0002-final.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 18 | `runs/e2e/d3-final-check/runtime` | task-0001 | r0002 | draft.md | `d8296dcd9717` | `18/task-0001-r0002-draft.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 19 | `runs/e2e/verify-real/runtime` | task-0004 | r0003 | final.md | `eb3af850e8bb` | `19/task-0004-r0003-final.md` | ✓ | ✓ | ✓ | ✓ | **✓** |
| 20 | `runs/e2e/d3-final-mock/runtime` | task-0003 | r0001 | final.md | `c3f641d8ade9` | `20/task-0003-r0001-final.md` | ✓ | ✓ | ✓ | ✓ | **✓** |

## 附加核对（证明「加标识」没有动原件）

- 原件 sha256 导出前后一致：20/20
- 原件正文逐行保留在导出件中：20/20

> 说明：导出件是**副本**，`write_artifact` 写下的原件与既有断言（含摘要、行数、校验）完全未改动。
> 本表是**技术验证材料**，签字后方可作为 G7 门禁证据。
