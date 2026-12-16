---
name: dsh-collab
description: Orchestrate DeepSeek Harness (DSH) under v0.3.1 Quality-First Max-Offload with Default Auto-Offload, Plan/Execute DSH-Delegation Plans, explore/code/write/review roles, 5-element contracts, tiered dual-review, 2-steer takeover redline, and dual-side Antigravity-vs-DSH token reporting.
---

# DSH Collaboration Workflow (`dsh-bridge` v0.3.1)

Use this skill whenever `dsh-bridge` is installed and healthy (`doctor.ok == true`): DSH is the **default execution engine** for heavy deterministic work (deep paper/PDF/document analysis, large codebase surveys, multi-file implementation, long-form writing/translation, and independent first-pass review), without requiring the user to mention "DSH" or "DeepSeek" on every prompt.

## Default Auto-Offload Triggers

- `explore` (`deepseek-flash`, `read-only`): long paper/PDF/document analysis & distillation, large codebase surveys, call-chain tracing, log analysis.
- `code` (`deepseek-flash`, `workspace-write`): code changes > ~15 lines, multi-file feature implementation/refactors, writing/fixing tests and build/test loops.
- `write` (`deepseek-flash`, `workspace-write`): long-form articles, technical translations (abstracts/sections), structured literature summaries, report/PPT drafts written directly to disk.
- `review` / `brainstorm` (`deepseek-reasoner`, `read-only`): independent first-pass audit (`dsh_fork_review`) for medium/high-risk changes or deep root-cause breakthroughs.

## Plan/Execute Mode Integration (Anti-Bypass Rule)

- When Antigravity runs in Plan/Execute two-phase mode, Planning turns MUST NOT embed large code implementations, full paper translations, or long prose into the plan for the built-in execution model to manually `edit_file`.
- Instead, for any task matching auto-offload criteria, the Planning turn MUST output a concise **DSH-Delegation Plan** (architecture/invariants + 5-Element Contract + verification commands) instructing the Execution turn to run `dsh_start` -> `dsh_wait` -> (`dsh_fork_review`) -> local verification -> `dsh_close` -> `dsh_task_report`.

## Antigravity Direct-Edit Whitelist (ONLY these 4 cases)

1. Trivial edits (<= ~15 lines in a single file);
2. Pure Q&A, architecture/requirement alignment, or final diff/evidence acceptance;
3. `dsh-bridge` unavailable (`doctor.ok == false`);
4. 2-Steer Takeover Redline triggered (same issue fails to converge after 2 `dsh_steer` corrections).

## Cross-Host / Remote Workspace Discipline

- When the target repo lives on a remote Linux host while `dsh-bridge` runs locally, do NOT fall back to manual Antigravity editing for convenience; clone/sync a local working copy for DSH `workspace-write` (then sync/push back) or delegate via remote workspace/SSH.

## Guardrails

- **Explicit confirmation only for**: destructive/irreversible actions (deleting data/branches, force push), ambiguous scope/architecture choices, `hard_budget_stop` overrides (`allow_24h_overage`, `allow_heavy_turn`, `allow_escalated`), and unattended overnight/scheduled loops.
- **Budget hard stops**: Never set `allow_24h_overage`, `allow_heavy_turn`, or `allow_escalated` when `hard_budget_stop` triggers without explicit user consent.
- **2-Steer takeover redline**: If DSH fails to converge on the same bug/section after 2 `dsh_steer` attempts, Antigravity takes over directly to resolve the root cause.
- **Session isolation & sanitization**: Bridge turns persist to an isolated `dsh_sessions/` directory (`sessions.isolate: true`), automatically clean up forked review clones, and redact secrets before returning (`security.sanitize_outputs: true`). Call `dsh_close` when finished to clean up completed worker sessions.
- Nested DSH subagents stay off (`disable_multi_agent: true`).

## Standard Workflow

1. **Align Once (or emit a DSH-Delegation Plan in Planning mode)**:
   - Define architecture/outline, in-scope vs out-of-scope boundaries, and objective acceptance criteria.
   - Pick a concise `task_id` (e.g., `feat-auth-refactor`) so all DSH turns and Antigravity's transcript window can be compared at task completion.
2. **Check Status & Warm Sessions (`dsh_status`, 0 tokens)**:
   - Check `doctor.ok`, 24h budget, and `reusable_sessions` (`idle_minutes <= 50` -> `reuse_warm`).
   - If `fleet_monitor.enabled` is true, read cluster GPU/NPU status directly from `fleet_monitor`.
3. **Dispatch DSH with the 5-Element Contract (`dsh_start`)**:
   - Choose the matching auto-offload role:
     - `explore` (`read-only`): survey repos/PDFs, trace call chains, analyze logs/papers.
     - `code` (`workspace-write`): implement features > ~15 lines, multi-file refactors, tests, self-fixing loops.
     - `write` (`workspace-write`): write full articles/reports/translations directly into files on disk.
     - `review` / `brainstorm` (`read-only`, `deepseek-reasoner`): independent first-pass audit or deep root-cause analysis.
   - Pass `task_id` (and `session_id` if resuming warm work). Instruct DSH to write large outputs to disk and return concise verification results.
4. **Adaptive Wait & Checkpoint Handling (`dsh_wait` / `dsh_steer`)**:
   - Call `dsh_wait(session_id=...)` without `wait_seconds` (`120s -> 180s -> 240s -> 300s`).
   - On `step_checkpoint`: inspect `recent_actions` and repo state; resume autonomously if making clean progress, steer with `dsh_steer` if drifting (max 2 steers on the same issue).
   - On `hard_budget_stop`: stop immediately and report exact numbers to the user.
5. **Tiered Dual-Review (`dsh_fork_review` + Antigravity Final Audit)**:
   - For medium/high-risk changes, call `dsh_fork_review(session_id=..., task_id=...)` so a strictly `read-only` `deepseek-reasoner` clone performs the first-pass audit without polluting the coding session.
   - Antigravity inspects core diffs, verification outputs, or `full_output_path` (if truncated) for final sign-off.
6. **Close & Dual-Side Token Report**:
   - Call `dsh_close(session_id=...)` when done.
   - Call `dsh_task_report(task_id=...)` (0 LLM cost) to display exact Antigravity vs. DSH blended & total token consumption (or run `scripts/task_report.py`).
