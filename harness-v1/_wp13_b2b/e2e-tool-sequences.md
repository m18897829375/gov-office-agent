# B2B e2e 工具序列（按会话，`>` 表示先后）

## b2b-e2e-01（fail，192.12 s，6 会话，48 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，18 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit > ask > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit > ask > biz.draft_validate > biz.draft_submit
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-ae0dc750ae4b547b", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}, {"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-99714864cb2df15d", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}, {"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-bf8be50aa991490a", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}, {"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-8204bd17b2deb478", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，7 次）：skill > biz.read_context > biz.revision_revise > biz.revision_revise > biz.draft_validate > biz.draft_validate > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_validate > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=1，2 次）：skill > biz.read_context

## b2b-e2e-02（fail，72.33 s，3 会话，20 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，8 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit > biz.draft_validate > biz.draft_write
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-96c67f7fd83925b0", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，9 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > ask > biz.revision_revise > biz.draft_validate > ask > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=1，3 次）：skill > biz.read_context > biz.draft_validate

## b2b-e2e-03（pass，149.44 s，7 会话，48 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，9 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_submit > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-8148f584b668d1f7", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}, {"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-94748379dcff5ef0", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r2 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，5 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_validate > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S2-initial-07`（initial/task-0004，exit=0，8 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit

## b2b-e2e-04（pass，174.2 s，7 会话，56 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，9 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_submit > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-a4e987335641f423", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，10 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_validate > ask > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，5 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S2-initial-07`（initial/task-0004，exit=0，12 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit

## b2b-e2e-05（fail，172.0 s，7 会话，56 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，9 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_submit > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-89d0e1d4afd82153", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}, {"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-927cb289fa1d5180", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r2 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，9 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=0，7 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S2-initial-07`（initial/task-0004，exit=0，12 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > ask > biz.draft_write > biz.draft_validate > ask > biz.draft_write > biz.draft_validate > ask

## b2b-e2e-06（pass，187.89 s，7 会话，57 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，8 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_submit > biz.draft_validate > biz.revision_revise > biz.draft_validate
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-bd3e48979d04e3c0", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，11 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S2-initial-07`（initial/task-0004，exit=0，12 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit

## b2b-e2e-07（pass，156.55 s，7 会话，50 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，11 次）：skill > biz.read_context > biz.draft_write > biz.draft_validate > biz.draft_validate > biz.draft_submit > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_validate > biz.draft_submit
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-8bd7f69e0bfd4969", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，7 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S2-initial-07`（initial/task-0004，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit

## b2b-e2e-08（pass，168.59 s，7 会话，56 次工具调用）

- `S2-initial-01`（initial/task-0001，exit=0，13 次）：skill > biz.read_context > biz.draft_validate > biz.draft_write > biz.draft_submit > biz.draft_validate > ask > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit > biz.task_status > biz.draft_validate
  - 409：[{"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-9422b8145e08b191", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r1 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}, {"tool": "mcp__business__biz_draft_submit", "call_id": "chatcmpl-tool-a29621eef6225c31", "status": "completed", "error": "state_conflict(409)", "error_message": "task-0001 r2 还没有通过确定性校验（validation.ok != true）：先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"}]
- `S2-revise-02`（revise/task-0001，exit=0，5 次）：skill > biz.read_context > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S3-initial-03`（initial/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S3-revise-04`（revise/task-0002，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.revision_revise > biz.draft_submit
- `S1-initial-05`（initial/task-0003，exit=0，7 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_submit
- `S1-revise-06`（revise/task-0003，exit=0，6 次）：skill > biz.read_context > biz.draft_validate > biz.revision_revise > biz.draft_validate > biz.draft_submit
- `S2-initial-07`（initial/task-0004，exit=0，11 次）：skill > biz.read_context > biz.draft_validate > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_write > biz.draft_validate > biz.draft_submit

