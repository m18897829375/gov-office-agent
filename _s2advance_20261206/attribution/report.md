# E233 单机同题对照与冻结 D 逐案归因

39924 同日按波次和序位重放，20 路 A/B/C 各含同日桥接的 20 题。全表 480 次，D 有 120 次。每格 60 份合成输入均在指定条款中匹配文种动作、依据、期限及联系方式，充分/不足/未知均为 60/0/0。独立缺材料诊断在表外。浏览器点击起算，最近秩，缺失排末。可编辑与可送审控件可同时出现。成功样本分位、各项 180 秒计数见 metrics.json。

|并发/版|正文|可编辑|可送审|≤180秒可送审|首屏r1|正文全分母 P50/P95 秒|送审全分母 P50/P95 秒|HTTP 201/502/504|
|---|---:|---:|---:|---:|---:|---|---|---|
|5-A|53|7|46|46|16|47.03/未达|48.51/未达|53/7/0|
|5-B|58|12|46|46|24|46.06/194.12|46.06/未达|58/2/0|
|5-C|55|9|46|46|26|47.44/未达|47.44/未达|55/5/0|
|5-D|58|15|43|43|41|44.07/274.80|44.07/未达|58/1/1|
|20-A|48|8|40|40|21|116.98/未达|116.98/未达|48/9/3|
|20-B|51|6|45|45|11|130.10/未达|132.07/未达|51/9/0|
|20-C|56|7|51|51|15|125.57/未达|125.57/未达|56/4/0|
|20-D|52|11|41|41|39|125.22/未达|125.22/未达|52/8/0|

## D 的 36 份损失

|主归因|5路（损失17/60）|20路（损失19/60）|可追溯原案|
|---|---:|---:|---|
|已落稿但会话失败|2|4|5路 field-32，504，r1、r2 均有非重放回执、提交审计与相符磁盘摘要|
|零落稿|0|4|20路 field-67 的写调用参数解码失败，未进入写工具|
|证据无法绑定／仅渲染失效|0/0|0/0|10 次均收到错误响应，未观察到成功响应后渲染丢失|
|有据交办误拦，全文未发现实质越界|10|8|20路 field-28，同收件人、同对象、同动作，校验仅报新增报送|
|材料外义务或事实，含同义交办误报|5|3|5路 field-34 新增资料岗统一汇总；field-24 是报告主体偏移，另 7 案中交付本身有据|
|真缺依据／其他或未知主因|0/0|0/0|主比较不含预设不足输入|

6 次落稿会话失败，原生会话中共有 9 个非重放独立版本（2+3+1+1+1+1），均由唯一非去重回执、同请求审计 commit、库内正文和磁盘 SHA-256 逐版确认。失败版本库内原生会话列可能为空，重建绑定由 HTTP 异常 meta 路径、业务任务 ID 和原生回执完成。历史交付代码能否直接使用这一离线绑定须另验。5 次在询问工具参数 JSON 解码时报错，另外 1 次为 504，DSH 明示超时，没有原生 final。

4 次零落稿均在 20 路。field-26、73 在初次校验后触达 max-tokens（末步各 8192 output tokens），field-38 在询问工具参数 JSON 解码时报错，field-67 在写工具参数解码时报错。四者均无执行成功的写操作、DB 版本及磁盘稿。解析错误定位于原生终态；模型生成异常的更深原因未知。

26 次均在当前可见版本看到单条“正文新增报送要求”提示。核对完整正文、办理条款与要素表后，18 次只有可支持交办，另 8 次还存在额外义务或事实。不得将替换报送关键词等同于整稿通过。对命名的人、对象、频率、主体变动及新增明确操作逐项核查；一般准确完整措辞与引用既有联系人未计为新增独立办理流程。此为材料一致性复核，未取得真实机关签阅。

E234 机制旁证单列。C-entry 5 份中 1 次已落稿恢复、1 次零落稿，3 个候选合计 5/5 已落稿自然异常恢复、另 1 次零落稿 502。见 _s2repair_20261205/field/post-entry/observation-1796531240579379800/summary.json。该批未进入本表各分母。

## 逐案索引

完整原文、原生会话、数据库查询用任务 ID、写入回执行、审计提交序号、磁盘摘要、同题 A/B/C 终态均见 losses-36.json。比较组已逐请求核对输入规范化摘要；同题可送审仅是程序观察。

|并发/题号|任务|终态|主归因|补充|A/B/C同题可送审|
|---|---|---|---|---|---|
|5/field-22|task-0003|HTTP 201 / 可编辑 r23|有据交办误拦|completed|否/否/是|
|5/field-24|task-0001|HTTP 201 / 可编辑 r1|材料外义务（报告主体偏移）|报告本应由发文机关向上级陈述，第三段却请收文机关将办理情况报至自身；“确认结果”也超出仅登记事实。|否/是/是|
|5/field-25|task-0004|HTTP 201 / 可编辑 r24|有据交办误拦|completed|是/是/否|
|5/field-28|task-0007|HTTP 201 / 可编辑 r1|有据交办误拦|completed|否/否/否|
|5/field-31|task-0012|HTTP 201 / 可编辑 r24|有据交办误拦|completed|否/否/是|
|5/field-32|task-0015|HTTP 504 / 无正文|已落稿但会话失败|超时|是/否/是|
|5/field-34|task-0014|HTTP 201 / 可编辑 r24|材料外义务（混合）|将统一汇总另行指派给资料岗。|是/是/否|
|5/field-40|task-0016|HTTP 201 / 可编辑 r1|有据交办误拦|completed|是/是/是|
|5/field-43|task-0023|HTTP 201 / 可编辑 r1|有据交办误拦|completed|是/是/否|
|5/field-46|task-0027|HTTP 201 / 可编辑 r1|材料外义务（混合）|要求业务组指定专人负责。|否/否/否|
|5/field-52|task-0034|HTTP 201 / 可编辑 r2|有据交办误拦|completed|是/否/是|
|5/field-55|task-0033|HTTP 201 / 可编辑 r3|有据交办误拦|completed|否/否/否|
|5/field-61|task-0043|HTTP 201 / 可编辑 r5|材料外义务（混合）|要求发现问题及时反馈并登记。|否/是/否|
|5/field-64|task-0044|HTTP 502 / 无正文|已落稿但会话失败|Tool call "ask_user_question": Unexpected non-whitespace character after JSON at position 289 (line 1 column 290)|否/否/否|
|5/field-67|task-0047|HTTP 201 / 可编辑 r3|材料外义务（混合）|强制由业务组负责人签字确认。|是/否/是|
|5/field-73|task-0055|HTTP 201 / 可编辑 r24|有据交办误拦|completed|是/是/是|
|5/field-76|task-0059|HTTP 201 / 可编辑 r5|有据交办误拦|completed|否/否/否|
|20/field-25|task-0010|HTTP 502 / 无正文|已落稿但会话失败|Tool call "ask_user_question": Unexpected non-whitespace character after JSON at position 317 (line 1 column 318)|否/否/是|
|20/field-26|task-0011|HTTP 502 / 无正文|零落稿|max-tokens|是/是/是|
|20/field-28|task-0012|HTTP 201 / 可编辑 r1|有据交办误拦|completed|是/否/是|
|20/field-31|task-0019|HTTP 502 / 无正文|已落稿但会话失败|Tool call "ask_user_question": Unexpected non-whitespace character after JSON at position 308 (line 1 column 309)|是/否/是|
|20/field-34|task-0008|HTTP 201 / 可编辑 r5|有据交办误拦|completed|否/否/否|
|20/field-37|task-0004|HTTP 201 / 可编辑 r24|材料外义务（混合）|发现问题应及时反馈并纠正。|是/否/是|
|20/field-38|task-0020|HTTP 502 / 无正文|零落稿|Tool call "ask_user_question": Unexpected non-whitespace character after JSON at position 409 (line 1 column 410)|是/是/是|
|20/field-43|task-0026|HTTP 201 / 可编辑 r1|有据交办误拦|completed|是/否/是|
|20/field-46|task-0022|HTTP 201 / 可编辑 r3|有据交办误拦|completed|否/否/否|
|20/field-49|task-0023|HTTP 201 / 可编辑 r1|有据交办误拦|completed|否/是/是|
|20/field-52|task-0034|HTTP 201 / 可编辑 r1|有据交办误拦|completed|否/是/否|
|20/field-58|task-0033|HTTP 201 / 可编辑 r1|材料外义务（混合）|指定专人，并要求资料岗汇总与核对。|否/是/否|
|20/field-61|task-0041|HTTP 201 / 可编辑 r3|材料外义务（混合）|发现问题及时记录并反馈。|否/是/是|
|20/field-62|task-0048|HTTP 502 / 无正文|已落稿但会话失败|Tool call "ask_user_question": Unexpected non-whitespace character after JSON at position 313 (line 1 column 314)|是/否/是|
|20/field-64|task-0051|HTTP 201 / 可编辑 r13|有据交办误拦|completed|否/是/否|
|20/field-67|task-0042|HTTP 502 / 无正文|零落稿|Tool call "mcp__business__biz_draft_write": Unexpected non-whitespace character after JSON at position 363 (line 1 column 364)|否/否/是|
|20/field-69|task-0047|HTTP 502 / 无正文|已落稿但会话失败|Tool call "ask_user_question": Unexpected non-whitespace character after JSON at position 270 (line 1 column 271)|否/是/是|
|20/field-73|task-0060|HTTP 502 / 无正文|零落稿|max-tokens|否/是/否|
|20/field-79|task-0056|HTTP 201 / 可编辑 r1|有据交办误拦|completed|否/是/是|
