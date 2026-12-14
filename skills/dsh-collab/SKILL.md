---
name: dsh-collab
description: Orchestrate DeepSeek Harness (DSH) as a budget-guarded worker/reviewer via the dsh-bridge MCP server while Gemini owns architecture, diff auditing, and user communication.
---

# DSH Collaboration Workflow (`dsh-bridge`)

Use this skill when the user explicitly requests DeepSeek / DSH assistance for multi-file implementation, test-fix loops, read-only code review, or deep root-cause brainstorming.

## Guardrails (Non-Negotiable)

- **Authorization gate**: Never invoke `dsh_start` or `dsh_fork_review` unless the user explicitly asked for DSH/DeepSeek or approved the delegation. (`dsh_status` is 0-token and always safe.)
- **Budget overrides are off-limits without approval**: Never pass `allow_24h_overage: true`, `allow_heavy_turn: true`, or `allow_escalated: true` without explicit user consent.
- **No blind nested subagents**: `dsh-bridge` disables DSH's internal `subagent` / `agent-team` plugins by default (`disable_multi_agent: true`) so token spend stays predictable.

## Standard Proxy Workflow

1. **Check Status & Warm Sessions (`dsh_status`, 0 tokens)**:
   - Inspect 24h blended token usage, cost estimate, active turns, and `reusable_sessions`.
   - If `fleet_monitor.enabled` is true, read cluster GPU/NPU availability directly from `fleet_monitor`.
2. **Start or Reuse a Warm Session (`dsh_start`)**:
   - **User-pinned session**: If the user specified a `session_id`, always reuse it.
   - **Worker session**: For same-`cwd` follow-up tasks with `idle_minutes <= 50` (`reuse_warm`), pass the existing `session_id` to keep Prompt Cache warm. Open a fresh session when `idle_minutes > 60` or `last_context_tokens >= 250K` on an unrelated topic.
   - **High-precision brief**: Provide exact file paths, symbol names, invariants, and verification commands in `prompt` so DSH avoids redundant search loops.
3. **Adaptive Wait & Mid-Turn Steering**:
   - If `status == "in_progress"`, call `dsh_wait(session_id=...)` **without `wait_seconds`** so the adaptive schedule (`120s -> 180s -> 240s -> 300s`) minimizes polling while waking immediately on completion or guardrail trigger.
   - Use `dsh_steer(session_id=..., instruction=...)` to course-correct mid-flight without losing session context.
   - If `status == "paused_by_guard"`:
     - `guard_kind == "step_checkpoint"`: inspect `recent_actions` and `git diff`; resume the same `session_id` if making clean progress, or stop and report if stuck.
     - `guard_kind == "hard_budget_stop"`: stop immediately and report exact usage numbers to the user.
4. **Forked Read-Only Review (`dsh_fork_review`)**:
   - Fork a finished coding session into a `read-only` review session (`dsh_fork_review`) to audit changes without polluting the parent coding transcript.
5. **Close Completed Sessions (`dsh_close`)**:
   - Call `dsh_close(session_id=...)` once a task is verified and no further follow-up is needed.
