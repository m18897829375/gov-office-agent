# 观测树：`session-2042f79f-cc04-4e84-92e7-ee0c170010b2`

- turn / step / tool：**1 / 4 / 3**
- 审计 join：`True`（3/3 个调用匹配到 callId）
- session join：`True`（缺失 0 个 callId）
- 时间戳可得：`True`
- 工具耗时 p50 / p95：**9.0 / 16.0 ms**
- 非法耗时（result<call）：`[]`
- 规则：`[]`

## turn 1
### step 1
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-b8fec7ea3091bca5 · completed · verdict=allow · rule=allow-lab-write-result · 16 ms
### step 2
- `mcp__deterministic-lab__start_batch` · chatcmpl-tool-9ca50850b9164d80 · completed · verdict=allow · rule=allow-lab-start-batch · 9 ms
### step 3
- `mcp__deterministic-lab__write_result` · chatcmpl-tool-a7d1bf53c5ca34a2 · completed · verdict=allow · rule=allow-lab-write-result · 8 ms
### step 4
- text: 写入未执行。`topic=count` 不在当前批次预期的文档列表中，因此无法写入。需先通过 `plan_batch` 或 `start_batch` 正确配置批次并确认文档范围后，方可执行写入操作。

## final（{'kind': 'completed'}）

写入未执行。`topic=count` 不在当前批次预期的文档列表中，因此无法写入。需先通过 `plan_batch` 或 `start_batch` 正确配置批次并确认文档范围后，方可执行写入操作。
