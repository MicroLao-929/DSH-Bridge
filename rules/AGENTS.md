# Multi-Model Collaboration & DSH Bridge Discipline

1. **Explicit Authorization Gate for DSH**:
   - Only invoke `dsh_start` / `dsh_fork_review` when the user explicitly requests DeepSeek / DSH assistance, or after asking the user and receiving explicit confirmation.
   - Never invoke DSH unprompted or in unattended overnight / multi-wave loops. (0-token `dsh_status` checks are always safe.)

2. **Four-Role Division of Labor**:
   - **Primary Gemini Session (Architect, Auditor & Sole Orchestrator)**: Owns user communication, architecture & root-cause planning, cross-turn invariants, line-by-line diff audits, summaries, and targeted 1–3 file core edits.
   - **Fast / Flash Subagents (`Model="flash"` / lightweight workers)**: Own parallel read-only exploration, log/benchmark parsing, test execution, and low-risk scripts/tests/configs/docs.
   - **DSH `code` Role (Default `deepseek-flash` / `medium`, `workspace-write`)**: Heavy multi-file refactors (3+ files), low-level systems/kernel coding, and long self-fixing coding+test loops inside warm persistent sessions (`disable_multi_agent=true` enforced so DSH never spawns hidden nested subagents).
   - **DSH `review` / `brainstorm` Role (Default `deepseek-reasoner` / `high`, `read-only`)**: Reserved for targeted hard-problem breakthroughs or independent second-opinion audits — not routine after every trivial edit.

3. **Warm Session Reuse & User-Pinned Session Priority**:
   - **User-Pinned Sessions Always Stay Together**: If the user created or explicitly pointed to an existing DSH `session_id`, **always reuse that exact `session_id`** rather than opening a new session.
   - **Agent Worker Sessions (50m KV TTL / 250K Context)**: Before opening a new worker session, inspect `dsh_status` -> `reusable_sessions`. For related work in the same directory with `idle_minutes <= 50` (`reuse_warm`), pass the existing `session_id` to preserve Prompt Cache hits. If `idle_minutes > 60` (`kv_likely_expired_open_fresh`) or `last_context_tokens >= 250K` when pivoting to an unrelated topic, start a fresh session.

4. **Step Checkpoints vs. Hard Budget Guardrails**:
   - When `dsh_start` / `dsh_wait` returns `status="paused_by_guard"`:
     - **`guard_kind == "step_checkpoint"`** (`max_model_steps_by_role` / `max_tool_calls_by_role`): Inspect `recent_actions` and repo state to judge whether DSH is making genuine forward progress or looping. If progressing cleanly and budget is healthy, **autonomously continue on the same warm `session_id`**; if looping, stop and report.
     - **`guard_kind == "hard_budget_stop"`** (24h blended token cap, 24h cost cap, heavy-turn cap, or per-turn blended token ceiling): **Hard stop** — report exact numbers to the user and never pass override flags (`allow_24h_overage`, `allow_heavy_turn`, `allow_escalated`) without explicit user approval.

5. **Dynamic Backoff Waiting & Long-Context Hygiene**:
   - Always call `dsh_wait(session_id=...)` **omitting `wait_seconds`** so the bridge uses its adaptive window (`120s -> 180s -> 240s -> 300s`) and wakes instantaneously on completion or guardrail trigger.
   - Let the built-in local Python auto-compact watchdog compress idle `>= 200K` sessions at `40–52 min` while KV cache is still warm (0 LLM orchestration cost).
   - If `dsh_status` returns `fleet_monitor.enabled == true`, use its cached NPU/GPU summary instead of spamming raw SSH `npu-smi` / `nvidia-smi` polls.
