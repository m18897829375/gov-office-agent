p='S3-DATA-LANDSCAPE-2026-12-02.md'
s=open(p,encoding='utf-8').read()
old='量与工时：深圳 10 区 + 市直部门，单区每年 2–5 场，三年约 **50–150 场**；广东全省 **200+**。先做 30 场试点：抓取 8 人时 + 配对 10 人时 + 抽检 20 人时 ≈ **40 人时**。'
new='量与工时：深圳 10 区 + 市直部门，单区每年约 2–5 场，三年约 **50–150 场**；广东全省 **200+**。先做 30 场试点：抓取 8 人时 + 配对 10 人时 + 抽检 20 人时 ≈ **40 人时**。\n\n已落种子样本：`h-track/futian-2023-05-13/`（7,189 字笔录 + 4,920 字报告）与 `h-track/baoan-2024-07-02/`（6 条意见逐条采纳），抽取脚本 `h-track/build_seed.py` 可复现。'
assert s.count(old)==1
s=s.replace(old,new)
open(p,'w',encoding='utf-8').write(s)
print('ok')
