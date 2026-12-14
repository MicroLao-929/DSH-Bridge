<p align="center">
  <img src="assets/logo.svg" width="96" height="96" alt="DSH Bridge Logo" />
</p>

<h1 align="center">DSH-Bridge</h1>

<p align="center">
  <strong>Budget-guarded local MCP bridge connecting Gemini (Antigravity &amp; Gemini CLI) to DeepSeek Harness (<code>dsh headless</code>).</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a>
</p>

---

## Why `DSH-Bridge`?

Pairing **Gemini** (long-context architecture planning, diff auditing, and user communication) with **DeepSeek Harness (`dsh`)** (fast multi-file execution, DeepSeek-Flash/Reasoner coding & self-fixing loops) becomes vastly cheaper, safer, and controllable when wired through a dedicated MCP bridge instead of ad-hoc CLI calls:

- **Automatic Headless Auth & Multi-Agent Isolation (`--patch`)**: `dsh --profile headless` disables `credentials`, `authorization`, and `deepseek-account` by default, and ships nested `subagent` / `agent-team` plugins. `DSH-Bridge` injects a per-turn temporary Cordis `--patch` YAML that unlocks your signed-in desktop `deepseek-account` (or `deepseek-official` API key) and disables nested subagents (`disable_multi_agent: true`) so token usage stays predictable.
- **Warm Persistent Sessions (Prompt Cache Preservation)**: Tracks `session_id` in a local JSONL ledger and surfaces `reusable_sessions` via `dsh_status` (0 tokens) with 50-minute KV TTL & 250K context recommendations, resuming warm sessions with `--session-id` instead of cold-starting every turn.
- **Pre-Flight + Mid-Turn Budget Circuit Breakers**:
  - Tracks 24h blended tokens (accurately normalizing DSH's exclusive `inputTokens` + `cacheReadTokens` schema), estimated USD cost, heavy turns (`>= 200K`), and escalated `code` turns.
  - Enforces per-turn blended-token ceilings (`hard_budget_stop`) and terminates runaway processes cleanly while preserving `session_id`.
- **Step Checkpoints vs. Hard Budget Stops**: Distinguishes anti-loop `step_checkpoint` pauses (`max_model_steps_by_role`, `max_tool_calls_by_role` — where Gemini inspects `recent_actions` and resumes autonomously if progressing) from `hard_budget_stop` pauses (which require explicit user approval).
- **Dynamic Backoff `dsh_wait` & Mid-Turn `dsh_steer`**: Escalates wait windows (`120s -> 180s -> 240s -> 300s`) while waking instantaneously on completion or guardrail triggers, and supports `dsh_steer` to redirect a running session without losing context.
- **Read-Only Forked Review (`dsh_fork_review`)**: Physically clones the parent session's `events.jsonl` under a fresh `session_id` and runs in strict `read-only` mode without mutating the parent coding transcript (with automatic summary fallback if the file cannot be located).
- **Pre-Expiration Warm Auto-Compact Watchdog (0 LLM Orchestration Cost)**: Pure-Python timer automatically runs `/compact` in `read-only` mode when a large session (`>= 200K` context) sits idle for `40–52 min` while KV cache is still warm, skipping once past `52 min`.
- **Optional 0-Token Fleet Monitor (`npu-top` / GPU Cache)**: Integrates with `npu-top` or the bundled zero-dependency [`scripts/fleet_monitor_server.py`](scripts/fleet_monitor_server.py) (`127.0.0.1:8788/api/agent/servers`, bypassing `HTTP_PROXY`) so agents read Ascend NPU / NVIDIA GPU status at 0 token cost.
- **Zero Dependencies & Cross-Platform**: Python 3.10+ stdlib only. Works on **Windows** (with Win32 Job Object `KILL_ON_JOB_CLOSE` + direct `dsh.cmd` Electron shim unwrapping), **macOS**, and **Linux**.

---

## Quick Start

```bash
git clone https://github.com/MicroLao-929/DSH-Bridge.git
cd DSH-Bridge
```

Install into **Antigravity (Global Plugin)** or **Gemini CLI**:

- **Windows (PowerShell)**:
  ```powershell
  .\install.ps1 -Target antigravity-global -Yes
  ```
- **macOS / Linux**:
  ```bash
  ./install.sh --target antigravity-global --yes
  ```
- **With 0-token NPU/GPU Fleet Monitor**:
  ```bash
  python3 scripts/setup.py --yes --target antigravity-global --enable-fleet-monitor
  ```

---

## Exposed MCP Tools

| Tool | Cost | Description |
| :--- | :--- | :--- |
| `dsh_status` | **0 tokens** | 24h usage summary, active config, active turns, `reusable_sessions` KV TTL hints, and optional `fleet_monitor`. |
| `dsh_start` | DSH turn | Start or resume a warm persistent session (`code` / `review` / `brainstorm`) with `--patch` isolation and circuit breakers. |
| `dsh_wait` | 0 tokens | Wait on an active turn with adaptive backoff (`120s -> 180s -> 240s -> 300s`); wakes instantaneously on events. |
| `dsh_steer` | DSH turn | Interrupt (if running) and resume the same `session_id` with mid-turn steering instructions. |
| `dsh_fork_review` | DSH turn | Fork an existing session into a strictly `read-only` review session without polluting the parent transcript. |
| `dsh_interrupt` | 0 tokens | Idempotently interrupt an active turn while keeping the persisted `session_id`. |
| `dsh_close` | 0 tokens | Stop tracking and retire a session from the reusable pool. |

---

## Testing

Run the full 0-token offline test suite:

```bash
python3 tests/test_dsh_bridge.py -v
```

## License

[MIT](LICENSE)
