# 候选 A 首次回放

三个历史对照题端到端首过 0/3。此前相同三题的首过为 1/3。A 的独立输入只触达 blind-01，其余五份在人工设定的运行停点之前没有创建业务任务。非计分的 instrument-check 仅用于确认浏览器导航后仍能保留响应，单列于专用目录。

|题号|首次持久化|同一会话后续|初次交付和证据|
|---|---|---|---|
|complete-01|r1 格式 1，要素 6/6|第二次 draft_write 产生逐字相同的 r2，审核单只绑定 r2|浏览器在取 POST body 时已导航，未保存首次默认版；单据排除 r1 送审|
|complete-02|零 revision|多次写入被 network=none 防护拒绝|首次 502，47.625 秒；无事后落稿|
|complete-03|r1 格式 1，要素 6/6|第二次 draft_write 产生逐字相同的 r2，审核单只绑定 r2|浏览器在取 POST body 时已导航，未保存首次默认版；单据排除 r1 送审|
|blind-01|r1 格式 1，要素 6/6|共 1 版，审核单 r1|POST 201 用时 22.578 秒，真实 Chromium 默认可见 r1 用时 22.844 秒，页面、GET r1 与磁盘 SHA256 一致；来源事实独立核验另列|

01 的原文规定两类正式挂失分别对应不同机构，稿中“或”的并列措辞模糊了对应关系。03 把按期展示渠道改为按期完成准备工作，并新增组织人员熟悉流程；见 paired-content-review.json。没有代签、人工指导修订、定稿或分发。

197 个冻结文件在运行前及运行后校验。工作台显示 DSH、biz、moe-a3b、mock=false；child-processes.jsonl 保存实际业务 MCP 子进程的脚本绝对路径和 SHA。最初的观察器在两个页面完成导航后读取网络体失败，其结果原样保留。observe_v2.py 在浏览器原生 fetch 的响应副本上记下首次返回、首次详情和审批单，然后由页面原脚本继续导航和渲染，用 DOM 读取正文和版本。observe_v2.py 预检产生的独立任务仅为仪表确认，未计分。

在本目录执行 python freeze.py verify、python baseline.py 和 python reconcile.py 可复算文件、历史结构得分和本轮技术指标。各题目录下 first-persisted.md、revision-chain.json、audit-sessions.json 与 review-chain.json 可回查正文、摘要、版号、调用及审批。runtime 内为原始产品证据。
独立复核确认 blind-01 的依据和事实通过。候选 A 实际触达的独立首尝 1/1；原预定六份中覆盖 1/6，未对其他五份作成绩推断。原始独立结论见相邻目录 s2-first-draft-20261204-independent-audit/candidate-A-blind-01.json。
