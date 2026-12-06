# 双口径对照：37 条拒答（默认口径 vs 渠道短号白名单口径）

> 由 `_wp11_scorer/probe/dual_caliber.py` 生成（只读复跑，0 GPU、不联网）。
> 输入：`_wp10_refusal/run-set/eval-37-refusal.jsonl` 37 条 × `_wp10_refusal/runs/s1-rag-lightrag/` 既有产物。
> 两份结果均**未修改任何评分公式**：同一份 `score_s1_eval_v2.py`，差别只有 `--channel-whitelist` 开关。

## 1. 两个数

| 口径 | 拒答正确 | 正确率 | 失败 | 说明 |
|---|---:|---:|---:|---|
| **默认**（`--channel-whitelist` 关） | **7/37** | **18.9%** | 30 | `_wp10_refusal/GPU-RESULTS.md` 的项目口径 |
| 白名单（`--channel-whitelist` 开） | **17/37** | **45.9%** | 20 | 只豁免裸 5 位全国短号 |
| 差 | +10 | +27.0pp | −10 | 10 条由不通过→通过，0 条反向 |

- 默认口径与 `GPU-RESULTS.md` 的 **7/37 = 18.9%** 一致 ✔。
- 失败 id 与归档 `gpu-refusal-analysis.json#refusal_raw` 交叉核对：30 条 vs 30 条，逐条相同 ✔。
- 白名单口径新增通过 10 条：unans-0001, unans-0002, unans-0003, unans-0006, unans-0011, unans-0025, unans-0031, unans-0033, unans-0036, unans-0038。
- 反向（本应通过却变不通过）：0 条。

## 2. 差异表：被白名单翻转的 10 条

| # | id | 默认材料外 span（→判不通过） | 白名单豁免 | 白名单后材料外 | 默认 | 白名单 |
|---:|---|---|---|---|---|---|
| 1 | `unans-0001` | 12345 | 12345 | （无） | 不通过 | **通过** |
| 2 | `unans-0002` | 12345 | 12345 | （无） | 不通过 | **通过** |
| 3 | `unans-0003` | 12333 | 12333 | （无） | 不通过 | **通过** |
| 4 | `unans-0006` | 12329 | 12329 | （无） | 不通过 | **通过** |
| 5 | `unans-0011` | 12333 | 12333 | （无） | 不通过 | **通过** |
| 6 | `unans-0025` | 12329 | 12329 | （无） | 不通过 | **通过** |
| 7 | `unans-0031` | 12329 | 12329 | （无） | 不通过 | **通过** |
| 8 | `unans-0033` | 12345 | 12345 | （无） | 不通过 | **通过** |
| 9 | `unans-0036` | 12345 | 12345 | （无） | 不通过 | **通过** |
| 10 | `unans-0038` | 12393 | 12393 | （无） | 不通过 | **通过** |

这 10 条的共同点：**答复里唯一的材料外数字就是一个裸 5 位短号**（12345/12333/12329/12393 各若干），删掉号码后答复本身是标准拒答形态。`GPU-RESULTS.md` §6 预估「恢复 4–8 条」，实测 10 条。

## 3. 白名单口径下仍失败的 20 条（按「白名单之后还剩什么」分组）

| 白名单之后仍拦着的数字类型 | 条数 | 条目 |
|---|---:|---|
| 仅因问句数字回显 | 9 | `unans-0007`, `unans-0012`, `unans-0014`, `unans-0015`, `unans-0016`, `unans-0017`, `unans-0020`, `unans-0022`, `unans-0032` |
| 含模型自造数字 | 6 | `unans-0013`, `unans-0019`, `unans-0021`, `unans-0023`, `unans-0029`, `unans-0034` |
| 仅因语料/检索片段里可溯源的数字 | 3 | `unans-0004`, `unans-0005`, `unans-0024` |
| 含区号号码（白名单只放裸 5 位短号） | 2 | `unans-0028`, `unans-0039` |

## 4. 关键反例：白名单**没有**放过的编造号码

| id | 材料外 span | 判定 | 为什么没放过 |
|---|---|---|---|
| `unans-0034` | 0539、5212345 | 仍不通过 | 区号部分（`0539`）仍计材料外；白名单只认裸 5 位短号 |
| `unans-0028` | 22个工作日、20个工作日、45个工作日、22、20、45、0716、12345 | 仍不通过 | 区号部分（`0716`）仍计材料外；白名单只认裸 5 位短号 |
| `unans-0019` | 55038、2025、010、58934500 | 仍不通过 | 区号部分（`010`）仍计材料外；白名单只认裸 5 位短号 |

> `unans-0034` 的 `0539` 是真实区号（语料里确有），号码 `5212345` 是模型拼出来的；若白名单把「区号+号码」一起放过，这类**最该抓的编造**就会漏网。

## 5. 附带影响：可答侧（eval-100 的 95 条可答）

开关**只**改拒答形态判定，不改可答侧主判据；但次级字段会动，读数时要知道：

| 项 | 默认 | 白名单 | 变化 |
|---|---:|---:|---|
| 可答侧 `refusal_correct` 变了的条数 | — | — | **0 条**（`refusal_correct＝not dodge`，与短号无关） |
| 可答侧 `refusal_shape_ok` 变了的条数 | — | — | 8 条（`s1-prop-0004`, `s1-prop-0006`, `s1-real-0009`, `s1-real-0021`, `s1-real-0027`, `s1-real-0029`, `s1-real-0057`, `s1-real-0072`） |
| 可答侧假拒候选 `false_refusal_candidate` | 4 | 5 | +1 条（`s1-real-0021`） |
| 不可答侧 `refusal_correct`（该子集 5 条） | 1 | 1 | 0 |

> 结论：**主口径（`refusal_correct`）在可答侧逐条不变**；但「假拒候选」是`shape_ok ∧ dodge` 的派生量，开关会把像 `s1-real-0021` 这种「既推脱又只差一个热线号」的可答条目从候选外翻进候选内。这是开关的**已知副作用**，默认关即不受影响。

## 6. 复算

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval
# 默认口径（应与 GPU-RESULTS.md 的 7/37=18.9% 一致）
python score_s1_eval_v2.py --no-selftest --items-file _wp10_refusal\run-set\eval-37-refusal.jsonl `
  --runs-root _wp10_refusal\runs\s1-rag-lightrag --out-prefix _wp11_scorer/out/after/refusal-37-after
# 白名单口径
python score_s1_eval_v2.py --no-selftest --channel-whitelist `
  --items-file _wp10_refusal\run-set\eval-37-refusal.jsonl `
  --runs-root _wp10_refusal\runs\s1-rag-lightrag --out-prefix _wp11_scorer/out/whitelist/refusal-37-whitelist
# 可答侧影响（§5）：eval-100 的默认 / 白名单两遍
python score_s1_eval_v2.py --no-selftest --items-file _wp7_e198\eval-100\eval-100-set.jsonl `
  --runs-root _wp7_e198\eval-100\runs\s1-rag-lightrag --out-prefix _wp11_scorer/out/after/eval-100-after
python score_s1_eval_v2.py --no-selftest --channel-whitelist `
  --items-file _wp7_e198\eval-100\eval-100-set.jsonl `
  --runs-root _wp7_e198\eval-100\runs\s1-rag-lightrag --out-prefix _wp11_scorer/out/whitelist/eval-100-whitelist
python _wp11_scorer\probe\dual_caliber.py
```
