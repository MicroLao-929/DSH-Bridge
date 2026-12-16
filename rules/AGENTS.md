# Multi-Model Collaboration & Quality-First Max-Offload Discipline (`DSH-Bridge` v0.3.1)

1. **Default Auto-Offload — DSH Is the Default Execution Engine**:
   - When `dsh-bridge` is installed and healthy (`dsh_status` / `doctor.ok == true`), Antigravity MUST automatically offload heavy deterministic work to DSH without requiring the user to mention "DSH" or "DeepSeek" on every prompt, and without a per-task opt-in gate.
   - **Antigravity (Architect, Auditor & Sole Orchestrator)**: Owns ambiguous requirement clarification, architecture & root-cause decisions, interface contracts, cross-turn invariants, final diff/document acceptance, and direct takeover if DSH stalls.
   - **DSH (`dsh-bridge` — Default Execution Workforce)** owns as much deterministic, objectively verifiable heavy work as possible so Antigravity context stays lean and focused. Explicit auto-offload triggers:
     - `explore` (`deepseek-flash`, `read-only`): long paper/PDF/document analysis & distillation, large codebase surveys, call-chain tracing, log analysis.
     - `code` (`deepseek-flash`, `workspace-write`): code changes > ~15 lines, multi-file feature implementation/refactors, writing/fixing tests and build/test loops.
     - `write` (`deepseek-flash`, `workspace-write`): long-form articles, technical translations (abstracts/sections), structured literature summaries, report/PPT drafts written directly to disk.
     - `review` / `brainstorm` (`deepseek-reasoner`, `read-only`): independent first-pass audit (`dsh_fork_review`) for medium/high-risk changes or deep root-cause breakthroughs.
   - **Antigravity Direct-Edit Whitelist (ONLY these 4 cases)**:
     1. Trivial edits (<= ~15 lines in a single file);
     2. Pure Q&A, architecture/requirement alignment, or final diff/evidence acceptance;
     3. `dsh-bridge` unavailable (`doctor.ok == false`);
     4. 2-Steer Takeover Redline triggered (same issue fails to converge after 2 `dsh_steer` corrections).
   - Nested DSH subagents stay off (`disable_multi_agent=true`) so execution remains transparent and bounded.
   - Bridge sessions run in an isolated persistence directory (`sessions.isolate=true`) with automatic fork cleanup and output credential sanitization (`security.sanitize_outputs=true`) so DSH Desktop stays uncluttered and secrets never leak into Antigravity context.

2. **Plan/Execute Mode Integration (Anti-Bypass Rule)**:
   - When Antigravity runs in Plan/Execute two-phase mode, Planning turns MUST NOT embed large code implementations, full paper translations, or long prose into the plan for the built-in execution model to manually `edit_file`.
   - Instead, for any task matching auto-offload criteria, the Planning turn MUST output a concise **DSH-Delegation Plan** (architecture/invariants + 5-Element Contract + verification commands) instructing the Execution turn to run `dsh_start` -> `dsh_wait` -> (`dsh_fork_review`) -> local verification -> `dsh_close` -> `dsh_task_report`.

3. **Cross-Host / Remote Workspace Discipline**:
   - When the target repo lives on a remote Linux host while `dsh-bridge` runs locally, do NOT fall back to manual Antigravity editing for convenience; clone/sync a local working copy for DSH `workspace-write` (then sync/push back) or delegate via remote workspace/SSH.

4. **Once-Aligned End-to-End Orchestration & Explicit Confirmation Guardrails**:
   - For non-trivial tasks, align once with the user on the architecture/outline and delegation plan, then execute the full pipeline (`explore` -> `code`/`write` -> `dsh_fork_review` -> targeted `dsh_steer` -> Antigravity final audit) autonomously without interrupting for routine intermediate steps.
   - Explicit user confirmation is required ONLY for: destructive/irreversible actions (deleting data/branches, force push), ambiguous scope/architecture choices, `hard_budget_stop` overrides (`allow_24h_overage`, `allow_heavy_turn`, `allow_escalated`), and unattended overnight/scheduled loops. (`dsh_status` and `dsh_task_report` are 0-LLM-cost and always safe.)

5. **5-Element Spec Contract (Light-In, Light-Out)**:
   - Every `dsh_start` brief must specify:
     1. **Scope & Non-Scope** (what to change and what not to touch);
     2. **Exact Anchors** (file paths, signatures, invariants, or outline + source paths);
     3. **Objective Acceptance Criteria** (exact test/build commands or article checklist);
     4. **Disk-First Large Outputs** (write full reports/code to disk; return only a concise summary, relying on `max_return_chars` spillover protection for safety);
     5. **Consistent `task_id` & Warm `session_id`** (tag related turns with `task_id` for dual-side token reporting and reuse warm sessions within the 50m KV TTL).

6. **Tiered Dual-Review & 2-Steer Takeover Redline**:
   - **Low-risk tasks** (helper scripts, pure unit tests, routine docs): DSH passes verification commands -> Antigravity checks `git diff --stat` and test output.
   - **Medium/high-risk tasks** (core logic, concurrency/state machines, low-level kernels, key reports): DSH implements & self-tests -> run `dsh_fork_review` (`read-only`, physical transcript clone) -> steer fixes via `dsh_steer` if needed -> Antigravity performs independent final review on core diffs/evidence.
   - **2-Steer Takeover Redline**: On `step_checkpoint`, inspect `recent_actions` and repo state; resume autonomously if progressing cleanly, or `dsh_steer` if drifting. If the same issue fails to converge after **2 `dsh_steer` corrections**, Antigravity takes over directly to fix the root cause before delegating remaining tests/cleanup back to DSH.

7. **Budget Circuit Breakers, Adaptive Wait & Dual-Side Token Telemetry**:
   - Never pass `allow_24h_overage`, `allow_heavy_turn`, or `allow_escalated` when `hard_budget_stop` triggers without explicit user approval.
   - Always call `dsh_wait(session_id=...)` omitting `wait_seconds` for adaptive backoff (`120s -> 180s -> 240s -> 300s`) with instant wakeup.
   - Call `dsh_task_report(task_id=...)` (0 LLM cost) when reporting final task cost/efficiency to show exact Antigravity vs. DSH blended & total token consumption.
