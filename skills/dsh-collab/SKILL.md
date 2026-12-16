---
name: dsh-collab
description: Orchestrate DeepSeek Harness (DSH) under the Quality-First Max-Offload strategy (explore/code/write/review roles, 5-element contracts, tiered dual-review, 2-steer takeover redline, and dual-side Antigravity-vs-DSH token reporting).
---

# DSH Collaboration Workflow (`dsh-bridge`)

Use this skill when the user asks to leverage DeepSeek / DSH for research, implementation, long-form writing, or second-opinion review while Antigravity retains architecture, invariants, and final acceptance.

## Guardrails

- **Authorization**: Only delegate via `dsh_start` / `dsh_fork_review` when the user requested DSH/DeepSeek or approved the delegation plan. (`dsh_status` and `dsh_task_report` are 0-LLM-cost and always safe.)
- **Budget hard stops**: Never set `allow_24h_overage`, `allow_heavy_turn`, or `allow_escalated` without explicit user consent.
- **2-Steer takeover redline**: If DSH fails to converge on the same bug/section after 2 `dsh_steer` attempts, Antigravity takes over directly to resolve the root cause.
- **Session isolation & sanitization**: Bridge turns persist to an isolated `dsh_sessions/` directory (`sessions.isolate: true`) and redact secrets before returning (`security.sanitize_outputs: true`). Call `dsh_close` when finished to clean up completed worker sessions.

## Standard Workflow

1. **Plan & Align Once**:
   - Define architecture/outline, in-scope vs out-of-scope boundaries, and objective acceptance criteria.
   - Pick a concise `task_id` (e.g., `feat-auth-refactor`) so all DSH turns and Antigravity's transcript window can be compared at task completion.
2. **Check Status & Warm Sessions (`dsh_status`, 0 tokens)**:
   - Check 24h budget and `reusable_sessions` (`idle_minutes <= 50` -> `reuse_warm`).
   - If `fleet_monitor.enabled` is true, read cluster GPU/NPU status directly from `fleet_monitor`.
3. **Dispatch DSH with the 5-Element Contract (`dsh_start`)**:
   - Choose the right role:
     - `explore` (`read-only`): survey repo, trace call chains, summarize logs/papers.
     - `code` (`workspace-write`): implement features, multi-file refactors, tests, self-fixing loops.
     - `write` (`workspace-write`): draft full articles/reports directly into files on disk.
     - `brainstorm` (`read-only`): deep root-cause analysis on tough bugs/perf gaps.
   - Pass `task_id` (and `session_id` if resuming warm work). Instruct DSH to write large outputs to disk and return concise verification results.
4. **Adaptive Wait & Checkpoint Handling (`dsh_wait` / `dsh_steer`)**:
   - Call `dsh_wait(session_id=...)` without `wait_seconds` (`120s -> 180s -> 240s -> 300s`).
   - On `step_checkpoint`: inspect `recent_actions` and repo state; resume autonomously if making clean progress, steer with `dsh_steer` if drifting (max 2 steers on the same issue).
   - On `hard_budget_stop`: stop immediately and report exact numbers to the user.
5. **Tiered Dual-Review (`dsh_fork_review` + Antigravity Final Audit)**:
   - For medium/high-risk changes, call `dsh_fork_review(session_id=..., task_id=...)` so a strictly `read-only` `deepseek-reasoner` clone performs the first-pass audit without polluting the coding session.
   - Antigravity inspects core diffs, verification outputs, or `full_output_path` (if truncated) for final sign-off.
6. **Close & Optional Dual-Side Token Report**:
   - Call `dsh_close(session_id=...)` when done.
   - When the user wants cost/token transparency, call `dsh_task_report(task_id=...)` (or run `scripts/task_report.py`) to display exact Antigravity vs. DSH token consumption.
