# S4 real-0007 gold 复核（FIX-14）

> 触发：`SCORER-IMPROVEMENT-BACKLOG.md` §6.7「S4 0007 gold 复核（「不动产权第」非规范词）」
> 结论：**「不动产权第」是规范词，gold 不改判。** 旧文件 `s4-eval-set-v1.jsonl` 未改动，也不需要新 gold 副本。

## 1. 样本事实

| 字段 | 值 |
|---|---|
| id | `s4-real-0007`（`s4-eval-set-v1.jsonl`） |
| 待审材料 | 「如，区自然资源和规划局将“不动产权第”误写为“不动产全”；」 |
| gold_answer（原文） | 同上一句（通报正文逐字片段） |
| gold_correct | `不动产权第` |
| gold_wrong | `不动产全` |
| error_type | 错别字（形近字） |
| real_level | L0（正确写法由发布机关在通报里直接给出，非人工注入） |
| 来源 | 遂宁市安居区人民政府办公室《关于2025年第三季度全区政府网站和政府系统政务新媒体普查情况的通报》（2025-10-29） |

## 2. 争议

- **judge（E185 复标）建议**：把 gold_correct 由「不动产权第」改成「不动产权证」，理由是「不动产权第」不像一个完整词。
- **eval-gold-verdicts-v2.jsonl 的裁定**：gold_correct 无误，判 E0 的条目 1 为真误报（把正确的「不动产权第」判成错），并指出 judge 的「第/证、全/证 音近」自造理由不成立。
- **backlog §6.7 的表述**（「不动产权第」非规范词）与 judge 同向，需要独立证据裁决。

## 3. 证据

1. **证书编号格式本身**：自然资源部《单一版不动产权证书使用和填写说明》第（四）项——
   「不动产权证书号：**A（B）C 不动产权第 D 号**」，其中 A 为省简称、B 为登记年度、C 为登记机构、D 为顺序号。
   即「不动产权第…号」是**编号的固定字面结构**，「不动产权第」在其中是规范写法。
   （[北京市政务服务网·单一版不动产权证书使用和填写说明](https://banshi.beijing.gov.cn/pubtask/download/a0e35d4f-00c1-442b-9781-9381068cacab.docx)、
   [济南市自然资源和规划局问答](https://www.jinan.gov.cn/col/col118356/art/2026/art_8b29161d90a14fef90bac42aefbcca6c.html)：
   「鲁（年份）济南市不动产权第\*\*\*\*\*\*号」；
   [江西省自然资源厅科普](http://bnr.jiangxi.gov.cn/jxszrzyt/gzdt313/pc/content/content_1963522660946878464.html)：
   「赣(2025)南昌市不动产权第1234567号」）
2. **材料即真值**：该样本 real_level=L0，待审材料与 gold 都是发布机关通报正文的连续逐字片段，正确写法（「不动产权第」）由发文机关直接给出。这是比二次判读更强的证据。
3. **改判后果**：若把 gold_correct 改成「不动产权证」，等于要求模型把「全→权」改成「全→权证」——会**破坏证书编号格式**（多出一个「证」字），且与该通报的原始差错口径（仅「全/权」一对形近字）不符；同时会把「纠正串是否逐字等于 gold_correct」这条本来正确的判据反转成错误判据。

## 4. 复核结论

| 问题 | 结论 |
|---|---|
| 「不动产权第」是否规范词 | **是**。它是不动产权证书号「A（B）C 不动产权第 D 号」的固定组成部分 |
| gold 是否改判 | **不改判**。`s4-eval-set-v1.jsonl` 保持原样，未生成新 gold 副本 |
| eval-gold-verdicts-v2 的裁定 | **维持**（gold 无误、E0 条目 1 为真误报） |
| 对评分器的影响 | 无。S4 不在本轮 v5 的存量重算集（71 条全为 S3 场景）内；v5 未改 S4 判据 |

## 5. 复现

```powershell
python -c "import json;r=[json.loads(l) for l in open('s4-eval-set-v1.jsonl',encoding='utf-8') if l.strip()];print([x for x in r if x['id']=='s4-real-0007'][0]['expected'])"
```
