# gold-kit：S3 纪要事实级评分工具

配套 `../S3-GOLD-SPEC.md`，用于把"会议记录 → 纪要"从"像不像参考稿"改成"事实对不对"。

## 文件

| 文件 | 用途 |
|---|---|
| `schema.json` | 金标 JSON Schema，标注前先过一遍 |
| `score_minutes.py` | 评分器，只依赖标准库 |
| `aliases.json` | 单位/人名/日期别名表，按项目实际维护 |
| `examples/build_demo.py` | 生成演示样本（`_demo=true`，**不是真实评测数据**） |
| `examples/gold.demo.jsonl` | 2 条演示金标 |
| `examples/pred.demo.jsonl` | 2 条演示预测（含 1 条编造、1 条错责任人） |
| `examples/result.demo.json` | 演示评分结果 |

## 跑一遍

```powershell
cd s3-eval\gold-kit
python examples\build_demo.py
python score_minutes.py --gold examples\gold.demo.jsonl `
                        --pred examples\pred.demo.jsonl `
                        --aliases aliases.json `
                        --out examples\result.demo.json
```

演示结果的关键读法：

| 样本 | decisions | actions | owner_acc | deadline_acc | 说明 |
|---|---|---|---|---|---|
| demo-g-001 | P 0.5 / R 1.0 | P 1.0 / R 0.5 | 1.0 | 1.0 | 多编了一条"新建政务服务中心"，证据在原文找不到 → `unsupported` |
| demo-g-002 | 1.0 / 1.0 | 1.0 / 1.0 | **0.0** | **0.0** | 任务抽对了，但责任人写成交通局（应为住建局）、期限写成 12-31（应为 07-31） |

demo-g-002 是设计要点：**任务配对和责任人/期限评分必须分开**。如果 owner 进匹配条件，这条会被判成"没抽到这个待办"，责任人准确率就只在已经对的样本上统计，0.95 会虚高。

## 接入真实数据

1. 按 `S3-GOLD-SPEC.md` 标注，产出 `gold-v1.jsonl`（一条一场）。
2. 模型输出转成同样结构（`decisions[] / action_items[]`，每条带 `evidence.quote`）。
3. 跑评分器，看 `gate`：
   - `unsupported_total > 0` → 失败，先修编造；
   - `attendance_violations_total > 0` → 失败，先修名单；
   - 两项为 0 才看 P/R/F1。
4. **只有 G 轨才允许把 `owner_acc / deadline_acc` 写进验收报告**。R/M 轨没有真责任人，只能报覆盖率。

## 已知限制

- `topic_sim` 用字符二元组 Jaccard，对同义改写不敏感。金标里可给 `topic` 加别名，或后续换 embedding。
- `attendance` 依赖预测里带 `mentioned_names`；如果模型只输出结构化字段，改从 `owner` 里筛人名。
- 中文数字只做了 1–10 的简单转换，"二十三"这类未覆盖，标注时尽量写成阿拉伯数字。
- 日期容差 ±3 天是经验值，按业务实际调整 `deadline_ok`。
