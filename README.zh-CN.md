<p align="center">
  <img src="assets/logo.svg" width="96" height="96" alt="DSH Bridge Logo" />
</p>

<h1 align="center">DSH-Bridge</h1>

<p align="center">
  <strong>“质量优先 + 最大化卸载”的本地 MCP 桥接器——让 Gemini（Antigravity / Gemini CLI）专注架构与终审，把可验证的重体力安全交给 DeepSeek Harness（<code>dsh headless</code>）。</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a>
</p>

---

## 为什么做 `DSH-Bridge`？

本插件采用 **Quality-First Max-Offload（按可验证性与决策风险分工）** 策略：凡是能定义清楚接口契约与客观验收标准的任务，全部在保障质量的前提下交给 **DSH** 闭环完成；架构设计、需求澄清、关键不变量与最终验收由 **Antigravity** 把关：

- **自动 `--patch` 鉴权、会话物理隔离与防嵌套套娃**：每轮动态生成临时 Cordis `--patch` YAML，自动解锁桌面端 `deepseek-account`（或 `deepseek-official` / 私有 OpenAI 兼容 `custom_provider`），默认将桥接会话单独落盘隔离（`sessions.isolate: true`，**绝不污染 DSH 桌面端侧边栏**，支持只读分叉自动清理、`dsh_close` 清理及 7 天过期自动回收），并默认禁用 DSH 内部 `subagent` / `agent-team`。
- **回传凭证脱敏（`security.sanitize_outputs`）**：在 DSH 返回结果、落盘文件及报错信息进入主控上下文前，自动剔除或掩码 API Key、`Bearer` 请求头、JWT、私钥块与带签名 URL。
- **零开销健康诊断（`doctor`）**：`dsh_status` 与 `python3 scripts/setup.py --doctor` 可 0 Token 检查 CLI、鉴权、隔离会话目录及遥测日志路径。
- **5 类角色预设（`explore` / `code` / `write` / `review` / `brainstorm`）**：覆盖只读大仓调研、功能编码与自修测试、长文档/报告落盘写作，以及 `deepseek-reasoner` 独立初审与深度排障。
- **防回灌截断保护（`max_return_chars`）**：当 DSH 返回内容过长时自动落盘保存完整文件（`full_output_path`），只向 Antigravity 回传头尾摘要（`final_text_truncated: true`），防止主控上下文被撑爆。
- **反重力 vs DSH 双边精确 Token 统计（`dsh_task_report` + `scripts/task_report.py`）**：零额外大模型开销，直接读取 Antigravity 原生 `transcript.jsonl` 与 DSH 本地账本 `.dsh_bridge_ledger.jsonl`，按 `task_id` 或会话输出双边未命中/缓存/输出对比与 DSH 分担占比。
- **温热会话复用 + 趁热自动压缩看门狗**：50 分钟 KV TTL 内复用 `session_id` 保持高缓存命中；空闲 `40–52 分钟` 且 `>= 200K` 上下文自动跑只读 `/compact`。
- **防死循环检查点与硬预算熔断**：区分 `step_checkpoint`（可自主判断续跑/纠偏）与 `hard_budget_stop`（24h Token/费用/单轮/重型轮次红线）；连续 2 次 `dsh_steer` 未收敛则由 Antigravity 接管定根因。
- **动态退避 `dsh_wait`、中途 `dsh_steer` 与无污染 `dsh_fork_review`**：等待窗口 `120s -> 180s -> 240s -> 300s` 自动拉长并瞬时唤醒；审查时物理克隆 `events.jsonl` 在严格 `read-only` 沙箱执行。
- **可选 0-Token 集群监控（`fleet_monitor`）**：兼容 `npu-top` 或自带零依赖 [`scripts/fleet_monitor_server.py`](scripts/fleet_monitor_server.py)（`127.0.0.1:8788`，自动绕过 `HTTP_PROXY`）。

---

## v0.3.1 — 默认自动卸载与 Plan/Execute 委派集成

- **Default Auto-Offload（默认自动卸载）**：只要 `dsh-bridge` 已安装且健康（`doctor.ok == true`），DSH 即为重体力确定性工作的默认执行引擎——`explore` 负责长论文/PDF/文档分析蒸馏、大仓库调研、调用链追踪与日志分析；`code` 负责超过约 15 行的代码改动、多文件功能实现/重构、测试编写与构建测试闭环；`write` 负责长文写作、技术翻译、结构化文献综述及报告/PPT 草稿；`review`/`brainstorm`（`dsh_fork_review`）负责中高风险改动的独立初审与深度定根因——无需用户每轮显式提及 “DSH” 或 “DeepSeek”。
- **Plan/Execute 模式集成（防绕过规则）**：在 Plan/Execute 两阶段模式下，Planning 轮次不得把大段代码实现、整篇论文翻译或长文塞进计划让内置执行模型手工 `edit_file`，而必须输出精简的 **DSH-Delegation Plan**（架构/不变量 + 5 要素契约 + 验证命令），指示 Execution 轮次执行 `dsh_start` -> `dsh_wait` -> (`dsh_fork_review`) -> 本地验证 -> `dsh_close` -> `dsh_task_report`。
- **直接编辑白名单与保留护栏**：Antigravity 仅在以下 4 种情况直接编辑：单文件 ≤ 约 15 行的琐碎修改；纯问答、架构/需求对齐或最终 diff/证据验收；`dsh-bridge` 不可用（`doctor.ok == false`）；触发 2 次 `dsh_steer` 接管红线。显式用户确认仍仅适用于破坏性/不可逆操作、范围/架构歧义、`hard_budget_stop` 覆盖（`allow_24h_overage`、`allow_heavy_turn`、`allow_escalated`）以及无人值守过夜/定时循环。
- **跨主机/远程工作区纪律**：目标仓库位于远程 Linux 主机而 `dsh-bridge` 在本地运行时，不得为图方便退回 Antigravity 手工编辑；应克隆/同步本地工作副本供 DSH `workspace-write` 使用（完成后同步/推回），或通过远程工作区/SSH 委派。

---

## 快速安装

```bash
git clone https://github.com/MicroLao-929/DSH-Bridge.git
cd DSH-Bridge
```

- **Windows (PowerShell)**：`.\install.ps1 -Target antigravity-global -Yes`
- **macOS / Linux**：`./install.sh --target antigravity-global --yes`
- **同时启用 0-Token NPU/GPU 集群监控**：`python3 scripts/setup.py --yes --target antigravity-global --enable-fleet-monitor`

---

## 暴露的 MCP 工具（共 8 个）

| 工具名 | 消耗 | 说明 |
| :--- | :--- | :--- |
| `dsh_status` | **0 tokens** | 查看有效配置、24h 用量、运行中轮次、`reusable_sessions` 复用建议及 `fleet_monitor`。 |
| `dsh_start` | DSH 轮次 | 启动或复用温热 `session_id`（支持 `explore` / `code` / `write` / `review` / `brainstorm` 及 `task_id`）。 |
| `dsh_wait` | 0 tokens | 等待任务完成，不传 `wait_seconds` 时按 `120s -> 180s -> 240s -> 300s` 自适应退避并瞬时唤醒。 |
| `dsh_steer` | DSH 轮次 | 中断（若运行中）并在同一 `session_id` 注入纠偏指令续跑。 |
| `dsh_fork_review` | DSH 轮次 | 物理克隆会话为只读审查线程，绝不污染原开发记录。 |
| `dsh_interrupt` | 0 tokens | 幂等中断当前轮次并保留 `session_id`。 |
| `dsh_close` | 0 tokens | 结束追踪、从复用池移除并清理隔离会话磁盘文件。 |
| `dsh_task_report` | **0 LLM 成本** | 按 `task_id` 或 `conversation_id` 输出 Antigravity 与 DSH 的真实 Token 消耗对比报表。 |

也可以在终端直接 **0 Token** 查看报表：

```bash
python3 scripts/task_report.py --task-id feat-auth-refactor
```

---

## 离线测试与协议

```bash
python3 -m unittest discover -s tests -v
```

[MIT License](LICENSE)
