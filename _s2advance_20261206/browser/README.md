# S2 首屏与异常交付离线回归

模型侧使用只监听本机随机端口的 OpenAI 兼容流式回放器。输入是存档的公开/合成演练会话中的模型文本、工具名称、工具参数和失败时的原始非法参数。只替换新运行分配的任务标识和会话关联标识。浏览器、正式 web_server --engine dsh、office/biz 原生 DSH、原生 MCP、数据库、网关和审计文件均为真实组件。桌面 Microsoft Edge 使用 Playwright 无头模式。每臂均复制 D-debug4 封签的 680 项，使用独立 home、运行库和端口。模型地址指向本地回放器，没有 GPU 推理、Pacer 或线上性能测量。

## 候选与结果

- candidate 只改 app.js。将当前 S2 草稿/驳回稿首条以“依据待补”开头的依据校验问题放入元数据首行，动态文字仍走 esc。与 D-debug4 同轨的 7 个请求分别跑过基线和候选。两份缺依据稿首屏提示从 0/2 到 2/2，两条送审路径各拦 2/2，草稿可编辑。改动没有解决基线原正文框过低的问题。
- candidate2 保留上述提示，加一项桌面布局变更。S2 页在 980px 及以上让元数据卡、原正文/修订卡并排。左栏保留任务状态和会话异常，右栏直接展示所选版本的原生 textarea 或只读 pre。未新增正文副本。layout.patch 可叠加到 grounding/candidate2，两个旧文件摘要经 layout_check.py 比对。低于断点沿用原单栏，本次验收两个桌面视口。
- 原件与复现逐案路径、SHA-256、独立 task_id 与 session_id、写尝试、实际版本、DB/磁盘/唯一回执/DOM 四方核对在 runs/paired-02/{baseline,candidate}/ 和 runs/paired-02/verified.json。七例共同得到 6 份前台同版正文。field-13 是生成写请求时输出非法 JSON，未执行写工具，502，零版本。field-34 是写出三份后会话异常，201 准确显示当前 r3。repeat-34 的原始 52 个模型步全部重放，包含 24 次写，回放实际 2 次 200，22 次 409，两份不同版本，无定向修订；回放强制重现原请求次数，不能据此推论真实模型收敛。
- 两份缺依据稿均实测键入、还原原文，普通提交和 gateway=true 提交各 409，无待审单。起草角色在单独的合格演练稿上批准被拒 403，待审阶段直接定稿被拒 409，审核人批准后起草人才可定稿。各臂分别逐行核实 26 条 SQLite journal_event 与 journal.ndjson，验证业务链 26 条和人审链 28 条。实际生成后没有替补模型步骤。另用生产恢复函数和隔离的证据/权限输入检查十种无法绑定情况，两臂均拒绝恢复。函数级反例与浏览器端到端证据分开保存在 binding-negative-controls.json。
- paired-01 是保留的首次探针失败。对缺材料的稿件，以 reviewer 身份点提交得到 409 依据拦截，早于预期的权限错误。后续 paired-02 如实记录该 409，另用合格稿验证角色权限。

## 怎样核对首屏

runs/layout-720 和 runs/layout-900 分别在 1280×720、1440×900 下新建浏览器上下文、从工作台填表并点击提交。基线和布局候选使用完全相同的四条存档轨迹。首次稳定显示与指定版本内容一致后等待 250 ms，不滚动、不聚焦正文，截图 stable-viewport.png。text-pixels.json 保存段落、字符偏移、像素框与滚动量。已送审稿另记录 DOM Range。对 textarea 和 pre 均在原生控件上把一小段实质文字瞬时换成全角空格，比较原图、消字图和恢复图；只计控件内变色足够且恢复原色的像素，并抽样做 elementFromPoint 遮挡检查。没有派发输入事件或保存替换文字。每份已见稿均核对恢复内容等于权威版本。题目缺依据时还对“依据待补”四字做完整矩形和三点无遮挡检查。截图及结果在每个对应题目目录。layout-verified.json 记录前后可见计数。

## 复跑

从本目录在 PowerShell 7 运行。每次使用新的 --run 名称，程序拒绝覆盖已有运行。

```powershell
python -B -X utf8 run.py --run paired-new
python -B -X utf8 verify.py paired-new
python -B -X utf8 negative_controls.py paired-new
python -B -X utf8 run.py --run layout-new-720 --labels baseline candidate2 --cases diag-02 diag-06 field-34 positive-13
python -B -X utf8 run.py --run layout-new-900 --viewport 1440 900 --labels baseline candidate2 --cases diag-02 diag-06 field-34 positive-13
python -B -X utf8 layout_check.py layout-new-720 layout-new-900
```

layout_check.py 默认核对归档 layout-720 与 layout-900。离线驱动仅依赖冻结输入、已安装的本机原生 DSH、Edge 和本机项目 Python 环境。所有 UI 均从产品静态文件加载；回放器位于实验目录，与产品分开。
## 组合候选与现场稿件二次查看

完整可运行树位于 ../delivery/candidate，SHA 清单为 ../delivery/sha256.json，seal.json 记录父版本和三处差异。复查补丁是否可叠加可在 grounding/candidate2 下执行 `git apply --check --verbose --ignore-space-change <layout.patch 的绝对路径>`。delivery.py 可用 --output 传入新的空路径重建完整树。

二次查看入口 second_view.py 只在现场全部波次完成并且被复制的工作台进程确已停止时运行。它逐文件比对原库和副本哈希，两套独立工作台从相同副本启动，以现场规则树和 delivery 整树分别提供 UI。每档原提交中的成功稿件在独立浏览器上下文中同时打开；原失败请求在全分母内记为缺正文。浏览器禁止发出写请求，组件模型地址只允许指向会记录所有 POST 并拒绝推理的本地端点。逐件绑定现场 task_id、revision、content_digest、真实原生 session_id，验证原始状态；两套视图结束后再比较任务状态和当前版本。此时测的是同一现场稿件的二次查看，无首次生成时延。

```powershell
python -B -X utf8 second_view.py --wave 2-candidate-5 --run new-5
python -B -X utf8 second_view.py --wave 3-candidate-20 --run new-20
python -B -X utf8 timing.py
```

timing-overlap.json 用本机时钟比较本地回放进程活动窗口与现场订单提交波次。窗口取实际准备文件和最后浏览器证据时间，仅说明同机活动重叠。二次查看的起止时间与现场 complete.json 对账。
## 现场同稿复看计数

2026-12-06 14:15:04 全部现场波次已结束。14:15:08 至 14:16:25 对两批已停服务的库副本做二次查看，端口与前端隔离，原 25 次提交均进分母。表内“正文”要求原版实质段落有完整文字范围在控件与视口内，真实字符有可还原的像素差并通过遮挡检查。“待补同时可见”要求编辑框、同版正文文字和“依据待补”均达标。

| 原波次 | 视口 | 可回读原稿 | 原布局正文 | 组合布局正文 | 原布局待补同时可见 | 组合布局待补同时可见 |
|---|---|---:|---:|---:|---:|---:|
| 5 路 | 1280×720 | 5/5 | 3/5 | 5/5 | 0/2 | 2/2 |
| 5 路 | 1440×900 | 5/5 | 5/5 | 5/5 | 0/2 | 2/2 |
| 20 路 | 1280×720 | 18/20 | 12/20 | 18/20 | 0/2 | 2/2 |
| 20 路 | 1440×900 | 18/20 | 18/20 | 18/20 | 0/2 | 2/2 |

20 路 field-13 和 diag-06 原为 502、零版本，无法展示。23 份已见稿均核实现场任务、版本、正文摘要与原生会话。副本工作台访问日志全为 GET，本机模型拒绝端点收到零请求。二次查看截图、逐案证据、原运行库逐文件摘要与起止时间都在 second-view/completed-waves-{5,20}。运行 check_second_view.py 可复核原库、复制库、访问日志、分母和结果，输出 second-view/checked.json。该比较不含组合候选首次调用 GPU 的交付率或时延。

先前离线回放与现场 GPU 单因素比较共享同一客户端机器。5 路两格均全程落在至少一个回放区间；20 路规则候选开头 27.777 秒与回放共存；20 路基线没有回放。保留完整时间轴，无法从这些观测量化客户端资源竞争的影响。
