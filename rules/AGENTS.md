# Multi-Model Collaboration & Quality-First Max-Offload Discipline (`DSH-Bridge`)

1. **Core Principle — Route by Verifiability & Decision Risk, Not Arbitrary Quotas**:
   - **Antigravity (Architect, Auditor & Sole Orchestrator)**: Owns ambiguous requirement clarification, architecture & root-cause decisions, interface contracts, cross-turn invariants, final diff/document acceptance, tiny 1–5 line edits, and direct takeover if DSH stalls.
   - **DSH (`dsh-bridge` — Primary Execution Workforce)**: Owns as much deterministic, objectively verifiable heavy work as possible so Antigravity context stays lean and focused:
     - `explore` (`deepseek-flash`, `read-only`): Large codebase surveys, call-chain tracing, log/paper distillation into structured summaries.
     - `code` (`deepseek-flash`, `workspace-write`): Feature implementation, multi-file refactors, unit tests, and self-fixing build/test loops.
     - `write` (`deepseek-flash`, `workspace-write`): Long technical articles, reports, and presentation drafts written directly to disk files from Antigravity's outline & data rules.
     - `review` / `brainstorm` (`deepseek-reasoner`, `read-only`): Independent first-pass defect audits (`dsh_fork_review`) and deep root-cause breakthroughs.
   - Nested DSH subagents stay off (`disable_multi_agent=true`) so execution remains transparent and bounded.
   - Bridge sessions run in an isolated persistence directory (`sessions.isolate=true`) with automatic fork cleanup and output credential sanitization (`security.sanitize_outputs=true`) so DSH Desktop stays uncluttered and secrets never leak into Antigravity context.

2. **Once-Confirmed End-to-End Orchestration**:
   - For non-trivial tasks, align once with the user on the architecture/outline and delegation plan.
   - Once the user confirms the plan (or explicitly requests DSH execution), execute the full pipeline (`explore` -> `code`/`write` -> `dsh_fork_review` -> targeted `dsh_steer` -> Antigravity final audit) autonomously without interrupting for routine intermediate steps.
   - Never invoke `dsh_start` / `dsh_fork_review` unprompted without user request/approval or in unattended overnight loops. (`dsh_status` and `dsh_task_report` are 0-LLM-cost and always safe.)

3. **5-Element Spec Contract (Light-In, Light-Out)**:
   - Every `dsh_start` brief must specify:
     1. **Scope & Non-Scope** (what to change and what not to touch);
     2. **Exact Anchors** (file paths, signatures, invariants, or outline + source paths);
     3. **Objective Acceptance Criteria** (exact test/build commands or article checklist);
     4. **Disk-First Large Outputs** (write full reports/code to disk; return only a concise summary, relying on `max_return_chars` spillover protection for safety);
     5. **Consistent `task_id` & Warm `session_id`** (tag related turns with `task_id` for dual-side token reporting and reuse warm sessions within the 50m KV TTL).

4. **Tiered Dual-Review & 2-Steer Takeover Redline**:
   - **Low-risk tasks** (helper scripts, pure unit tests, routine docs): DSH passes verification commands -> Antigravity checks `git diff --stat` and test output.
   - **Medium/high-risk tasks** (core logic, concurrency/state machines, low-level kernels, key reports): DSH implements & self-tests -> run `dsh_fork_review` (`read-only`, physical transcript clone) -> steer fixes via `dsh_steer` if needed -> Antigravity performs independent final review on core diffs/evidence.
   - **2-Steer Takeover Redline**: On `step_checkpoint`, inspect `recent_actions` and repo state; resume autonomously if progressing cleanly, or `dsh_steer` if drifting. If the same issue fails to converge after **2 `dsh_steer` corrections**, Antigravity takes over directly to fix the root cause before delegating remaining tests/cleanup back to DSH.

5. **Budget Circuit Breakers, Adaptive Wait & Dual-Side Token Telemetry**:
   - Never pass `allow_24h_overage`, `allow_heavy_turn`, or `allow_escalated` when `hard_budget_stop` triggers without explicit user approval.
   - Always call `dsh_wait(session_id=...)` omitting `wait_seconds` for adaptive backoff (`120s -> 180s -> 240s -> 300s`) with instant wakeup.
   - Call `dsh_task_report(task_id=...)` (0 LLM cost) when reporting final task cost/efficiency to show exact Antigravity vs. DSH blended & total token consumption.
