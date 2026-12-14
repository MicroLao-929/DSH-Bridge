<p align="center">
  <img src="assets/logo.svg" width="96" height="96" alt="DSH Bridge Logo" />
</p>

<h1 align="center">DSH-Bridge</h1>

<p align="center">
  <strong>带预算熔断与温热会话保活的本地 MCP 桥接器——让 Gemini（Antigravity / Gemini CLI）安全指挥 DeepSeek Harness（<code>dsh headless</code>）。</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a>
</p>

---

## 为什么做 `DSH-Bridge`？

将 **Gemini**（长上下文架构规划、Diff 审计、用户沟通）与 **DeepSeek Harness（`dsh`）**（多文件执行、自修测试闭环）结合时，直接散落调用 `dsh headless` 会面临三个实际痛点：默认 `headless` profile 禁用了桌面端登录凭证、容易触发无边界的循环或嵌套 subagent 烧额度、且缺少只读分叉审查和缓存保活。

`DSH-Bridge` 用**零外部依赖的纯 Python（stdlib）MCP Server** 在协议与生命周期层解决了这些问题：

- **自动打通 Headless 鉴权与防嵌套套娃（`--patch`）**：每次调用自动生成临时 Cordis `--patch` YAML——按桌面端配置自动解锁 `credentials` / `authorization` / `deepseek-account`（或切换 `deepseek-official`），并默认禁用内部 `subagent` / `agent-team`（`disable_multi_agent: true`），杜绝失控嵌套调用。
- **温热会话复用（Prompt Cache 保活）**：通过本地账本 `.dsh_bridge_ledger.jsonl` 追踪每个 `session_id` 的空闲时间与上下文长度，`dsh_status`（0 Token）直接给出 `50 分钟 KV TTL` 复用建议，续跑时复用 `--session-id` 保持高缓存命中。
- **事前 + 事中双层预算熔断**：
  - 精确兼容 DSH 独有的 `inputTokens`（不含 `cacheReadTokens`）统计口径，追踪 24h 混合 Token、估算费用、重型轮次（`>= 200K`）与升档次数；
  - 单轮或 24h 触达预算红线（`hard_budget_stop`）立即终止进程并保留 `session_id`。
- **区分“防死循环检查点”与“硬预算熔断”**：
  - `step_checkpoint`（步数 / 工具调用上限）：由 Gemini 检查 `recent_actions` 与代码改动，确认正常推进时自主续跑同一温热会话；
  - `hard_budget_stop`（Token / 费用 / 重型轮次硬顶）：强制停机并向用户汇报精确数字，未经明确批准严禁跳过。
- **动态退避 `dsh_wait` 与中途纠偏 `dsh_steer`**：等待窗口按 `120s -> 180s -> 240s -> 300s` 自适应拉长，同时任务完成或触发护栏时瞬时唤醒；支持 `dsh_steer` 在保留原会话上下文的前提下中途纠偏。
- **无污染只读分叉审计（`dsh_fork_review`）**：物理克隆父会话的 `events.jsonl` 为独立 `session_id`，在严格 `read-only` 沙箱下完成审查而不污染主开发线程（找不到原转录文件时自动降级为摘要交接）。
- **过期前趁热自动压缩看门狗（0 LLM 编排成本）**：纯 Python 后台定时器检测空闲 `40–52 分钟` 且上下文 `>= 200K` 的大会话，自动以 `read-only` 模式触发 `/compact` 趁热压缩；超过 `52 分钟` 则直接跳过。
- **可选 0-Token 集群监控（`fleet_monitor`）**：兼容 `npu-top` 或自带零依赖 [`scripts/fleet_monitor_server.py`](scripts/fleet_monitor_server.py)（监听 `127.0.0.1:8788` 且自动绕过 `HTTP_PROXY`），0 Token 获取昇腾 NPU / NVIDIA GPU 空闲状态。
- **零依赖跨平台**：仅需 Python 3.10+ 标准库；Windows 下内置 Win32 Job Object（`KILL_ON_JOB_CLOSE`）防孤儿进程，并自动解包 `dsh.cmd` 直连 Electron 运行时避免多余 `cmd.exe` 外壳。

---

## 快速安装

```bash
git clone https://github.com/MicroLao-929/DSH-Bridge.git
cd DSH-Bridge
```

一键安装到 **Antigravity 全局插件**（或 `antigravity-workspace` / `gemini-cli`）：

- **Windows (PowerShell)**：
  ```powershell
  .\install.ps1 -Target antigravity-global -Yes
  ```
- **macOS / Linux**：
  ```bash
  ./install.sh --target antigravity-global --yes
  ```
- **同时启用 0-Token NPU/GPU 集群监控**：
  ```bash
  python3 scripts/setup.py --yes --target antigravity-global --enable-fleet-monitor
  ```

---

## 暴露的 MCP 工具

| 工具名 | 消耗 | 说明 |
| :--- | :--- | :--- |
| `dsh_status` | **0 tokens** | 查看有效配置、24h 用量汇总、运行中轮次、可复用温热会话（50m KV TTL）及 `fleet_monitor`。 |
| `dsh_start` | DSH 轮次 | 启动或复用温热 `session_id`（`code` / `review` / `brainstorm`），带 `--patch` 隔离与护栏。 |
| `dsh_wait` | 0 tokens | 等待运行中任务，不传 `wait_seconds` 时按 `120s -> 180s -> 240s -> 300s` 自适应退避并支持瞬时唤醒。 |
| `dsh_steer` | DSH 轮次 | 中断（若运行中）并在同一 `session_id` 上注入中途纠偏指令续跑。 |
| `dsh_fork_review` | DSH 轮次 | 将编码会话克隆为只读审查会话，绝不污染原开发记录。 |
| `dsh_interrupt` | 0 tokens | 幂等中断当前轮次并保留已落盘的 `session_id`。 |
| `dsh_close` | 0 tokens | 结束追踪并从可复用会话池移除。 |

---

## 离线单元测试

无需消耗任何 DeepSeek Token，跨平台运行全套单测：

```bash
python3 tests/test_dsh_bridge.py -v
```

## 开源协议

[MIT](LICENSE)
