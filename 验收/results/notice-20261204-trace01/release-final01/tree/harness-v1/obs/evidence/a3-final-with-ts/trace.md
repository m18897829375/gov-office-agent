# 观测树：`session-41f52bc8-b7dd-40f6-ac97-79cf3effb0ca`

- turn / step / tool：**1 / 23 / 22**
- 审计 join：`True`（22/22 个调用匹配到 callId）
- session join：`True`（缺失 0 个 callId）
- 时间戳可得：`True`
- 工具耗时 p50 / p95：**12.0 / 20.0 ms**
- 非法耗时（result<call）：`[]`
- 规则：`[]`

## turn 1
### step 1
- `mcp__deterministic-lab__start_batch` · chatcmpl-tool-a4e5649a7e15536a · completed · verdict=allow · rule=allow-lab-start-batch · 20 ms
### step 2
- `mcp__deterministic-lab__read_doc` · chatcmpl-tool-bfbdac6f45c79ab6 · completed · verdict=allow · rule=allow-lab-read · 63 ms
### step 3
- `mcp__deterministic-lab__extract_fields` · chatcmpl-tool-a9ef8c796091c7a1 · completed · verdict=allow · rule=allow-lab-read · 14 ms
### step 4
- `mcp__deterministic-lab__validate_fields` · chatcmpl-tool-84bd130a6e1f5736 · completed · verdict=allow · rule=allow-lab-read · 14 ms
### step 5
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-a429e88710dc8e65 · completed · verdict=allow · rule=allow-lab-write-result · 10 ms
### step 6
- `mcp__deterministic-lab__read_doc` · chatcmpl-tool-a17f205ec446ae02 · completed · verdict=allow · rule=allow-lab-read · 14 ms
### step 7
- `mcp__deterministic-lab__extract_fields` · chatcmpl-tool-b664b450c85e6725 · completed · verdict=allow · rule=allow-lab-read · 11 ms
### step 8
- `mcp__deterministic-lab__validate_fields` · chatcmpl-tool-bc898a3f80dfd37e · completed · verdict=allow · rule=allow-lab-read · 12 ms
### step 9
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-9af3e638a11aa986 · completed · verdict=allow · rule=allow-lab-write-result · 9 ms
### step 10
- `mcp__deterministic-lab__read_doc` · chatcmpl-tool-8dc0c13ffe001306 · completed · verdict=allow · rule=allow-lab-read · 13 ms
### step 11
- `mcp__deterministic-lab__extract_fields` · chatcmpl-tool-9fca9584935a9f16 · completed · verdict=allow · rule=allow-lab-read · 11 ms
### step 12
- `mcp__deterministic-lab__validate_fields` · chatcmpl-tool-9f8b85124a326e04 · completed · verdict=allow · rule=allow-lab-read · 11 ms
### step 13
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-83e40a696b022b79 · completed · verdict=allow · rule=allow-lab-write-result · 14 ms
### step 14
- `mcp__deterministic-lab__read_doc` · chatcmpl-tool-938a2c7cb9f313b5 · completed · verdict=allow · rule=allow-lab-read · 14 ms
### step 15
- `mcp__deterministic-lab__extract_fields` · chatcmpl-tool-a7bb4772524f305e · completed · verdict=allow · rule=allow-lab-read · 11 ms
### step 16
- `mcp__deterministic-lab__validate_fields` · chatcmpl-tool-89d0dbcf335f3453 · completed · verdict=allow · rule=allow-lab-read · 12 ms
### step 17
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-9f433117d180fbb1 · completed · verdict=allow · rule=allow-lab-write-result · 12 ms
### step 18
- `mcp__deterministic-lab__read_doc` · chatcmpl-tool-8d6c452f06b8a05d · completed · verdict=allow · rule=allow-lab-read · 12 ms
### step 19
- `mcp__deterministic-lab__extract_fields` · chatcmpl-tool-be8ae53bb0f9ad42 · completed · verdict=allow · rule=allow-lab-read · 11 ms
### step 20
- `mcp__deterministic-lab__validate_fields` · chatcmpl-tool-94efd1383fb3aea2 · completed · verdict=allow · rule=allow-lab-read · 11 ms
### step 21
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-ac2a6befbe7a729b · completed · verdict=allow · rule=allow-lab-write-result · 10 ms
### step 22
- `mcp__deterministic-lab__finish` · chatcmpl-tool-bb8b894c4d4f46e4 · completed · verdict=allow · rule=allow-lab-finish · 18 ms
### step 23
- text: 所有文档已成功处理并写入结果：01_standard_cn.txt、02_english.txt、03_label_variants.txt、04_table.txt、05_noisy_ocr.txt。批次任务已完成。

## final（{'kind': 'completed'}）

所有文档已成功处理并写入结果：01_standard_cn.txt、02_english.txt、03_label_variants.txt、04_table.txt、05_noisy_ocr.txt。批次任务已完成。
