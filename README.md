<p align="center">
  <img src="assets/logo.svg" width="96" height="96" alt="DSH Bridge Logo" />
</p>

<h1 align="center">DSH-Bridge</h1>

<p align="center">
  <strong>Quality-first, budget-guarded local MCP bridge connecting Gemini (Antigravity &amp; Gemini CLI) to DeepSeek Harness (<code>dsh headless</code>).</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <a href="README.zh-CN.md">简体中文</a>
</p>

---

## Why `DSH-Bridge`?

`DSH-Bridge` lets **Antigravity** act as architect, contract designer, and final auditor while offloading as much verifiable execution work (`explore`, `code`, `write`, `review`, `brainstorm`) as possible to **DeepSeek Harness (`dsh`)** without sacrificing quality or context hygiene:

- **Automatic Headless Auth, Session Isolation & Multi-Agent Guard (`--patch`)**: Injects a per-turn Cordis `--patch` YAML unlocking your signed-in `deepseek-account` (or `deepseek-official` / private OpenAI-compatible `custom_provider`), redirecting worker session persistence to an isolated bridge directory (`sessions.isolate: true`, zero clutter in your DSH Desktop sidebar, with automatic fork cleanup & 7-day TTL pruning), and disabling nested `subagent` / `agent-team` plugins (`disable_multi_agent: true`).
- **Credential & Secret Sanitization (`security.sanitize_outputs`)**: Redacts API keys, `Bearer` headers, JWTs, private key blocks, and signed URLs from DSH outputs and error messages before returning or spilling to disk.
- **Built-in `doctor` Diagnostics**: `dsh_status` and `python3 scripts/setup.py --doctor` verify DSH CLI resolution, provider, isolated session storage, and telemetry paths at 0 token cost.
- **5 Specialized Roles (`explore`, `code`, `write`, `review`, `brainstorm`)**: Route read-only codebase surveys (`explore`), multi-file coding & test loops (`code`), disk-first long-form writing (`write`), and `deepseek-reasoner` audits/root-cause analysis (`review` / `brainstorm`) cleanly.
- **Anti-Bloat Output Spillover (`max_return_chars`)**: Oversized DSH outputs automatically spill to disk (`full_output_path`) while returning a bounded head+tail summary (`final_text_truncated: true`) so DSH never floods Antigravity's context window.
- **Dual-Side Per-Task Token Telemetry (`dsh_task_report` + `scripts/task_report.py`)**: Reads Antigravity's native `transcript.jsonl` (`input_tokens`, `cache_read_tokens`, `output_tokens`) alongside DSH's `.dsh_bridge_ledger.jsonl` at **0 LLM orchestration cost** to report exact per-task / per-conversation token ratios and DSH offload share.
- **Warm Persistent Sessions + Pre-Expiration Warm Auto-Compact**: Reuses `session_id` within the 50-minute KV TTL and runs `/compact` in `read-only` mode when `>= 200K` context sits idle for `40–52 min`.
- **Step Checkpoints vs. Hard Budget Circuit Breakers**: Distinguishes anti-loop `step_checkpoint` pauses from `hard_budget_stop` limits (24h blended tokens, optional USD cap, per-turn token cap, heavy/escalated turn caps).
- **Dynamic Backoff `dsh_wait`, Mid-Turn `dsh_steer`, & Physical `dsh_fork_review`**: Escalates wait windows (`120s -> 180s -> 240s -> 300s`) with instant wakeup, supports mid-turn steering, and physically clones `events.jsonl` for strictly `read-only` forked review.
- **Optional 0-Token Fleet Monitor (`npu-top` / GPU Cache)**: Integrates with `npu-top` or [`scripts/fleet_monitor_server.py`](scripts/fleet_monitor_server.py) (`127.0.0.1:8788`, bypassing `HTTP_PROXY`).

---

## v0.3.1 — Default Auto-Offload & Plan/Execute Delegation

- **Default Auto-Offload**: When `dsh-bridge` is installed and healthy (`doctor.ok == true`), DSH is the default execution engine for heavy deterministic work—`explore` for long papers/PDFs, large codebase surveys, call-chain tracing, and log analysis; `code` for code changes > ~15 lines, multi-file features/refactors, tests, and build/test loops; `write` for long-form articles, technical translations, structured literature summaries, and report/PPT drafts; `review`/`brainstorm` via `dsh_fork_review` for independent first-pass audits and deep root-cause work—without requiring the user to mention "DSH" or "DeepSeek" on every prompt.
- **Plan/Execute Integration (Anti-Bypass)**: In Plan/Execute two-phase mode, Planning turns output a concise **DSH-Delegation Plan** (architecture/invariants + 5-Element Contract + verification commands) instead of embedding large code, full translations, or long prose for manual `edit_file`; the Execution turn runs `dsh_start` -> `dsh_wait` -> (`dsh_fork_review`) -> local verification -> `dsh_close` -> `dsh_task_report`.
- **Direct-Edit Whitelist & Preserved Guardrails**: Antigravity edits directly only for trivial edits (<= ~15 lines in a single file), pure Q&A/alignment/final acceptance, `dsh-bridge` unavailable (`doctor.ok == false`), or the 2-Steer Takeover Redline. Explicit confirmation remains required only for destructive/irreversible actions, ambiguous scope/architecture choices, `hard_budget_stop` overrides (`allow_24h_overage`, `allow_heavy_turn`, `allow_escalated`), and unattended overnight/scheduled loops.
- **Cross-Host Discipline**: For repositories on a remote Linux host, clone/sync a local working copy for DSH `workspace-write` (then sync/push back) or delegate via remote workspace/SSH rather than falling back to manual Antigravity editing.

---

## Quick Start

```bash
git clone https://github.com/MicroLao-929/DSH-Bridge.git
cd DSH-Bridge
```

- **Windows (PowerShell)**: `.\install.ps1 -Target antigravity-global -Yes`
- **macOS / Linux**: `./install.sh --target antigravity-global --yes`
- **With 0-token NPU/GPU Fleet Monitor**: `python3 scripts/setup.py --yes --target antigravity-global --enable-fleet-monitor`

---

## Exposed MCP Tools (8 Tools)

| Tool | Cost | Description |
| :--- | :--- | :--- |
| `dsh_status` | **0 tokens** | 24h usage summary, active config, active turns, `reusable_sessions` KV TTL hints, and optional `fleet_monitor`. |
| `dsh_start` | DSH turn | Start or resume a warm persistent session (`explore` / `code` / `write` / `review` / `brainstorm`) with optional `task_id`. |
| `dsh_wait` | 0 tokens | Wait on an active turn with adaptive backoff (`120s -> 180s -> 240s -> 300s`); wakes instantaneously on events. |
| `dsh_steer` | DSH turn | Interrupt (if running) and resume the same `session_id` with mid-turn steering instructions. |
| `dsh_fork_review` | DSH turn | Clone an existing session into a strictly `read-only` review session without polluting the parent transcript. |
| `dsh_interrupt` | 0 tokens | Idempotently interrupt an active turn while keeping the persisted `session_id`. |
| `dsh_close` | 0 tokens | Stop tracking, retire from reusable pool, and delete isolated session files on disk. |
| `dsh_task_report` | **0 LLM cost** | Exact dual-side token comparison (Antigravity `transcript.jsonl` vs DSH ledger) by `task_id` or `conversation_id`. |

You can also inspect dual-side tokens directly from the terminal with **0 tokens**:

```bash
python3 scripts/task_report.py --task-id feat-auth-refactor
```

---

## Testing & License

```bash
python3 -m unittest discover -s tests -v
```

Licensed under [MIT](LICENSE).
