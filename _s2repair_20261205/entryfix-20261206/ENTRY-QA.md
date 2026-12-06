# S2 启动代理回归记录

C-entry 与 D-entry 各自从父版本逐文件核对后复制。父子清单、独立差异和排除清单位于 qa/C 和 qa/D。仅排除了父清单中两个 agent-eval 历史 runs 输入。qa/entry-seal.json 记录父子清单及控制实验的 SHA-256。

在当前目录运行 python ./probe.py C-entry 可在临时目录复现离线回归。另三种参数为 C、D、D-entry。需要本机 Python、项目现有依赖、Playwright 与 Microsoft Edge。运行前设置 PYTHONDONTWRITEBYTECODE=1。

probe 使用实际 build_app、真实回环 socket、启动器的 build_dsh_generator、原生 DSHGenerator、代理与 MCP HTTP 回调。Edge 加载主页后用同源 fetch 发送请求。本组只注入 DSH 子进程执行器，核验 HTTP 响应、SQLite 记录、原生格式模拟会话证据及业务 revision。点击表单、真实模型及工具在真实 DSH 主机内执行由场务另验。两候选同键跨租户的断言是拒绝复用其他租户的结果并分配不同任务；第二租户端使用故障注入。

后续真实单案应将 qa/C 或 qa/D 的 sha256.json 清单对应候选拷贝至独立运行目录。进入该副本 harness-v1，在场务正常业务环境中运行 python dsh/setup_home.py，再以专属 GOV_SCENARIO_RUN_ROOT 运行 python scripts/web_server.py --engine dsh --host 127.0.0.1 --port <场务指定端口>。此处只核验离线路径，未启动模型。补充实验独立于 780 主矩阵。
