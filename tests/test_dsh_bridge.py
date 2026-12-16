#!/usr/bin/env python3
"""Offline 0-token unit test suite for DSH-Bridge."""

from __future__ import annotations

import datetime
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "server"))
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import dsh_bridge_mcp as mod  # noqa: E402
import setup as setup_mod  # noqa: E402


FAKE_DSH_SCRIPT = r'''
import json, os, re, sys, time
from pathlib import Path

args = sys.argv[1:]
def get_opt(flag, default=None):
    if flag in args:
        idx = args.index(flag)
        if idx + 1 < len(args):
            return args[idx + 1]
    return default

patch_path = get_opt("--patch")
session_id = get_opt("--session-id") or "session-fake-0001"
perm_mode = get_opt("--permission-mode", "workspace-write")
prompt = sys.stdin.read() if args and args[-1] == "-" else args[-1]

patch_text = Path(patch_path).read_text(encoding="utf-8") if patch_path and Path(patch_path).is_file() else ""
m_root = re.search(r"id:\s*session-persistence-jsonl\s*\n\s*config:\s*\n\s*root:\s*(.+)", patch_text)
if m_root:
    sessions_root = Path(json.loads(m_root.group(1).strip()))
else:
    dsh_home = Path(os.environ.get("DSH_HOME", Path.home() / ".dsh"))
    sessions_root = dsh_home / "sessions"

sess_dir = sessions_root / "fake-proj" / session_id
sess_dir.mkdir(parents=True, exist_ok=True)
events_file = sess_dir / "events.jsonl"
with events_file.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps({"type": "session", "sessionId": session_id, "cwd": os.getcwd()}) + "\n")

def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()

emit({"type": "session", "sessionId": session_id, "cwd": os.getcwd()})
emit({"type": "status", "phase": "turn_start", "turn": 1})

behavior = os.environ.get("FAKE_DSH_BEHAVIOR", "normal")
if behavior == "slow":
    time.sleep(0.35)
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    emit({"type": "text", "text": "SLOW_DONE"})
    emit({"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"inputTokens": 100, "outputTokens": 10, "cacheReadTokens": 900, "cacheWriteTokens": 0, "totalTokens": 1010}})
    emit({"type": "status", "phase": "turn_end", "turn": 1, "reason": {"kind": "completed"}})
    emit({"type": "final", "sessionId": session_id, "reason": {"kind": "completed"}, "text": "SLOW_DONE"})
elif behavior == "many_steps":
    for step in range(1, 20):
        emit({"type": "status", "phase": "step_start", "turn": 1, "step": step})
        emit({"type": "tool_call", "toolName": "read_file"})
        emit({"type": "status", "phase": "step_end", "turn": 1, "step": step, "usage": {"inputTokens": 50, "outputTokens": 10, "cacheReadTokens": 100, "cacheWriteTokens": 0, "totalTokens": 160}})
        time.sleep(0.05)
    emit({"type": "final", "sessionId": session_id, "reason": {"kind": "completed"}, "text": "FINISHED_ALL"})
elif behavior == "huge_tokens":
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    emit({"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"inputTokens": 600000, "outputTokens": 5000, "cacheReadTokens": 0, "cacheWriteTokens": 0, "totalTokens": 605000}})
    time.sleep(0.3)
    emit({"type": "final", "sessionId": session_id, "reason": {"kind": "completed"}, "text": "HUGE"})
elif behavior == "long_output":
    big_text = "BEGIN_" + ("A" * 1200) + "_END"
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    emit({"type": "text", "text": big_text})
    emit({"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"inputTokens": 120, "outputTokens": 300, "cacheReadTokens": 1000, "cacheWriteTokens": 0, "totalTokens": 1420}})
    emit({"type": "final", "sessionId": session_id, "reason": {"kind": "completed"}, "text": big_text})
elif behavior == "secret_leak":
    leaked = (
        "Normal line https://github.com/MicroLao-929/DSH-Bridge\n"
        "Authorization: Bearer super_secret_token_123456\n"
        "Signed: https://example.com/obj?X-Amz-Signature=deadbeef12345\n"
        "JWT: eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signature12345\n"
        "Done cleanly."
    )
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    emit({"type": "text", "text": leaked})
    emit({"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"inputTokens": 40, "outputTokens": 20, "cacheReadTokens": 0, "cacheWriteTokens": 0, "totalTokens": 60}})
    emit({"type": "final", "sessionId": session_id, "reason": {"kind": "completed"}, "text": leaked})
elif behavior == "hang_until_killed":
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    time.sleep(30)
else:
    patch_text = Path(patch_path).read_text(encoding="utf-8") if patch_path and Path(patch_path).is_file() else ""
    emit({"type": "status", "phase": "step_start", "turn": 1, "step": 1})
    reply = json.dumps({"perm": perm_mode, "prompt": prompt[:80], "has_patch": bool(patch_text), "multi_disabled": "subagent" in patch_text})
    emit({"type": "text", "text": reply})
    emit({"type": "status", "phase": "step_end", "turn": 1, "step": 1, "usage": {"inputTokens": 239, "outputTokens": 3, "cacheReadTokens": 7808, "cacheWriteTokens": 0, "totalTokens": 8050}})
    emit({"type": "status", "phase": "turn_end", "turn": 1, "reason": {"kind": "completed"}})
    emit({"type": "final", "sessionId": session_id, "reason": {"kind": "completed"}, "text": reply})
'''


class TestDSHBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="dsh-bridge-test-"))
        self.dsh_home = self.tmp_dir / "dsh_home"
        self.dsh_home.mkdir(parents=True, exist_ok=True)
        self.workdir = self.tmp_dir / "workspace"
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.fake_cli = self.tmp_dir / "fake_dsh.py"
        self.fake_cli.write_text(FAKE_DSH_SCRIPT, encoding="utf-8")
        self.ledger_path = self.tmp_dir / "ledger.jsonl"
        self.config_path = self.tmp_dir / "dsh_bridge.config.json"
        self._write_config({})

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _write_config(self, overrides: dict) -> None:
        cfg = {
            "provider": "deepseek-account",
            "dsh_home": str(self.dsh_home),
            "roles": {
                "explore": {"model": "deepseek-flash", "effort": "medium", "sandbox": "read-only"},
                "code": {"model": "deepseek-flash", "effort": "medium", "sandbox": "workspace-write"},
                "write": {"model": "deepseek-flash", "effort": "medium", "sandbox": "workspace-write"},
                "review": {"model": "deepseek-reasoner", "effort": "high", "sandbox": "read-only"},
                "brainstorm": {"model": "deepseek-reasoner", "effort": "high", "sandbox": "read-only"},
            },
            "limits": {
                "max_24h_blended_tokens": 5_000_000,
                "max_24h_cost_usd": 0.0,
                "max_turn_blended_tokens": 500_000,
                "max_tool_calls_by_role": {"explore": 250, "code": 300, "write": 200, "review": 200, "brainstorm": 200},
                "max_model_steps_by_role": {"explore": 150, "code": 200, "write": 150, "review": 120, "brainstorm": 120},
                "max_heavy_turns_24h": 5,
                "max_escalated_24h": 3,
            },
            "output": {"max_return_chars": 4000, "full_output_dir": ""},
            "auto_compact": {"enabled": False},
            "fleet_monitor": {"enabled": False, "url": "http://127.0.0.1:8788"},
            "disable_multi_agent": True,
        }
        cfg = mod._deep_merge(cfg, overrides)
        self.config_path.write_text(json.dumps(cfg), encoding="utf-8")

    def _make_bridge(self, start_watchdog: bool = False) -> mod.DSHBridge:
        env_patch = {
            "DSH_BRIDGE_CMD_JSON": json.dumps([sys.executable, str(self.fake_cli)]),
            "DSH_HOME": str(self.dsh_home),
        }
        with mock.patch.dict(os.environ, env_patch, clear=False):
            bridge = mod.DSHBridge(
                config_path=self.config_path,
                ledger_path=self.ledger_path,
                start_watchdog=start_watchdog,
            )
            return bridge

    def test_compute_blended_tokens_dsh_and_openai_schemas(self) -> None:
        # DSH schema: inputTokens is exclusive of cacheReadTokens
        dsh_norm = mod.compute_blended_tokens(
            {"inputTokens": 239, "outputTokens": 3, "cacheReadTokens": 7808, "cacheWriteTokens": 0, "totalTokens": 8050}
        )
        self.assertEqual(dsh_norm["uncached_input"], 239)
        self.assertEqual(dsh_norm["cached_input"], 7808)
        self.assertEqual(dsh_norm["blended_tokens"], 242)
        self.assertEqual(dsh_norm["context_tokens"], 8047)
        self.assertGreater(dsh_norm["cache_hit_pct"], 96.0)

        # OpenAI inclusive schema: input_tokens includes cached_input_tokens
        oai_norm = mod.compute_blended_tokens(
            {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 50, "total_tokens": 1050}
        )
        self.assertEqual(oai_norm["uncached_input"], 200)
        self.assertEqual(oai_norm["cached_input"], 800)
        self.assertEqual(oai_norm["blended_tokens"], 250)

    def test_build_runtime_patch_yaml_and_provider_detection(self) -> None:
        prof = self.dsh_home / "profiles" / "desktop"
        prof.mkdir(parents=True, exist_ok=True)
        (prof / "cordis.patch.yml").write_text(
            "- id: agent-default-model\n  config:\n    provider: deepseek-account\n    model: deepseek-flash\n",
            encoding="utf-8",
        )
        self.assertEqual(mod.detect_default_provider(self.dsh_home), "deepseek-account")

        yml = mod.build_runtime_patch_yaml("deepseek-account", "deepseek-flash", disable_multi_agent=True)
        self.assertIn("id: credentials", yml)
        self.assertIn("id: authorization", yml)
        self.assertIn("id: deepseek-account", yml)
        self.assertIn("id: tool-agent-team", yml)

        yml_api = mod.build_runtime_patch_yaml("deepseek-official", "deepseek-reasoner", disable_multi_agent=False)
        self.assertNotIn("id: deepseek-account", yml_api)
        self.assertNotIn("id: tool-agent-team", yml_api)

    def test_end_to_end_start_and_ledger_and_warm_reuse(self) -> None:
        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                res = bridge.tool_start({"prompt": "say hello", "cwd": str(self.workdir)})
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["session_id"], "session-fake-0001")
            payload = json.loads(res["final_text"])
            self.assertEqual(payload["perm"], "workspace-write")
            self.assertTrue(payload["has_patch"])
            self.assertTrue(payload["multi_disabled"])

            st = bridge.tool_status()
            self.assertEqual(st["usage_24h"]["turns_24h"], 1)
            self.assertEqual(st["usage_24h"]["blended_tokens_24h"], 242)
            self.assertEqual(len(st["reusable_sessions"]), 1)
            self.assertEqual(st["reusable_sessions"][0]["recommendation"], "reuse_warm")
        finally:
            bridge.shutdown()

    def test_preflight_budget_guardrails(self) -> None:
        self._write_config({"limits": {"max_24h_blended_tokens": 100}})
        ledger = mod.UsageLedger(self.ledger_path)
        ledger.append(
            {
                "kind": "turn",
                "timestamp": mod.utc_iso(),
                "session_id": "session-old",
                "blended_tokens": 150,
                "est_cost_usd": 0.5,
            }
        )
        bridge = self._make_bridge()
        try:
            res = bridge.tool_start({"prompt": "work", "cwd": str(self.workdir)})
            self.assertEqual(res["status"], "blocked")
            self.assertEqual(res["guard_kind"], "hard_budget_stop")

            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                ok = bridge.tool_start({"prompt": "work", "cwd": str(self.workdir), "allow_24h_overage": True})
            self.assertEqual(ok["status"], "completed")
        finally:
            bridge.shutdown()

    def test_mid_turn_step_checkpoint_and_hard_budget_stop(self) -> None:
        self._write_config({"limits": {"max_model_steps_by_role": {"code": 3, "review": 3, "brainstorm": 3}}})
        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "many_steps", "DSH_HOME": str(self.dsh_home)}):
                res = bridge.tool_start({"prompt": "loop", "cwd": str(self.workdir)})
            self.assertEqual(res["status"], "paused_by_guard")
            self.assertEqual(res["guard_kind"], "step_checkpoint")
            self.assertGreaterEqual(res["model_steps"], 3)
        finally:
            bridge.shutdown()

        self._write_config({"limits": {"max_turn_blended_tokens": 100_000}})
        bridge2 = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "huge_tokens", "DSH_HOME": str(self.dsh_home)}):
                res2 = bridge2.tool_start({"prompt": "huge", "cwd": str(self.workdir)})
            self.assertEqual(res2["status"], "paused_by_guard")
            self.assertEqual(res2["guard_kind"], "hard_budget_stop")
        finally:
            bridge2.shutdown()

    def test_adaptive_wait_and_instant_wakeup(self) -> None:
        t = mod.ActiveTurnState(role="code", model="deepseek-flash", effort="medium", sandbox="workspace-write", cwd=".", session_id="s1")
        self.assertEqual([t.next_adaptive_wait_seconds() for _ in range(5)], [120.0, 180.0, 240.0, 300.0, 300.0])

        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "slow", "DSH_HOME": str(self.dsh_home)}):
                res = bridge.tool_start({"prompt": "slow", "cwd": str(self.workdir)})
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["final_text"], "SLOW_DONE")
        finally:
            bridge.shutdown()

    def test_steer_and_interrupt(self) -> None:
        bridge = self._make_bridge()
        try:
            # Start hanging turn manually with short wait
            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "hang_until_killed", "DSH_HOME": str(self.dsh_home)}):
                cmd, env, patch_path = bridge._build_dsh_command(prompt="hang", model="deepseek-flash", sandbox="workspace-write", session_id="session-hang-1")
                turn = mod.ActiveTurnState(role="code", model="deepseek-flash", effort="medium", sandbox="workspace-write", cwd=str(self.workdir), session_id="session-hang-1")
                turn.patch_file = patch_path
                bridge._turns["session-hang-1"] = turn
                threading.Thread(target=bridge._run_turn_process, args=(turn, cmd, env, "hang"), daemon=True).start()
                snap = bridge.wait_for_turn("session-hang-1", wait_seconds=0.3)
                self.assertEqual(snap["status"], "in_progress")

            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "normal", "DSH_HOME": str(self.dsh_home)}):
                steered = bridge.tool_steer({"session_id": "session-hang-1", "instruction": "switch approach", "cwd": str(self.workdir)})
            self.assertEqual(steered["status"], "completed")
            self.assertIn("MID-TURN STEERING", steered["final_text"])
        finally:
            bridge.shutdown()

    def test_fork_review_physical_clone_and_fallback(self) -> None:
        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                parent = bridge.tool_start({"prompt": "initial code", "cwd": str(self.workdir)})
                parent_sid = parent["session_id"]
                forked = bridge.tool_fork_review({"session_id": parent_sid, "prompt": "audit code", "cwd": str(self.workdir)})
            self.assertEqual(forked["status"], "completed")
            self.assertEqual(forked["fork_mode"], "physical_clone")
            self.assertNotEqual(forked["session_id"], parent_sid)
            self.assertEqual(json.loads(forked["final_text"])["perm"], "read-only")

            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                fb = bridge.tool_fork_review({"session_id": "session-nonexistent-999", "prompt": "audit", "cwd": str(self.workdir)})
            self.assertEqual(fb["status"], "completed")
            self.assertEqual(fb["fork_mode"], "summary_fallback")
        finally:
            bridge.shutdown()

    def test_auto_compact_watchdog_window(self) -> None:
        self._write_config({"auto_compact": {"enabled": True, "idle_minutes": 40.0, "max_idle_minutes": 52.0, "min_context_tokens": 200_000}})
        now = mod.utc_now()
        ledger = mod.UsageLedger(self.ledger_path)
        ledger.append({"kind": "turn", "timestamp": mod.utc_iso(now - datetime.timedelta(minutes=45)), "session_id": "session-warm-big", "cwd": str(self.workdir), "model": "deepseek-flash", "last_context_tokens": 220_000, "blended_tokens": 1000})
        ledger.append({"kind": "turn", "timestamp": mod.utc_iso(now - datetime.timedelta(minutes=58)), "session_id": "session-expired-big", "cwd": str(self.workdir), "model": "deepseek-flash", "last_context_tokens": 220_000, "blended_tokens": 1000})
        ledger.append({"kind": "turn", "timestamp": mod.utc_iso(now - datetime.timedelta(minutes=45)), "session_id": "session-warm-small", "cwd": str(self.workdir), "model": "deepseek-flash", "last_context_tokens": 50_000, "blended_tokens": 1000})

        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                actions = bridge.run_auto_compact_sweep(now=now)
            self.assertEqual(len(actions), 1)
            self.assertEqual(actions[0]["session_id"], "session-warm-big")
            self.assertTrue(actions[0]["ok"])

            # Idempotent second sweep does not compact again
            self.assertEqual(bridge.run_auto_compact_sweep(now=now), [])
        finally:
            bridge.shutdown()

    def test_fleet_monitor_bypasses_proxy(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = json.dumps({"servers": [{"name": "npu-1", "ok": True}]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: object) -> None:
                return

        srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9"}):
                res = mod.fetch_fleet_monitor_summary({"enabled": True, "url": f"http://127.0.0.1:{port}"})
            self.assertTrue(res["ok"])
            self.assertEqual(res["data"]["servers"][0]["name"], "npu-1")
        finally:
            srv.shutdown()
            srv.server_close()

    def test_mcp_jsonrpc_dispatch(self) -> None:
        bridge = self._make_bridge()
        server = mod.MCPStdioServer(bridge)
        try:
            init = server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
            assert init is not None
            self.assertEqual(init["result"]["serverInfo"]["name"], "dsh-bridge")

            tools_resp = server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
            assert tools_resp is not None
            names = [t["name"] for t in tools_resp["result"]["tools"]]
            self.assertEqual(
                names,
                ["dsh_status", "dsh_start", "dsh_wait", "dsh_steer", "dsh_fork_review", "dsh_interrupt", "dsh_close", "dsh_task_report"],
            )

            status_resp = server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "dsh_status", "arguments": {}}})
            assert status_resp is not None
            self.assertFalse(status_resp["result"]["isError"])

            err_resp = server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "unknown_tool", "arguments": {}}})
            assert err_resp is not None
            self.assertTrue(err_resp["result"]["isError"])
        finally:
            bridge.shutdown()

    def test_setup_antigravity_workspace_installer(self) -> None:
        res = setup_mod.install_bridge(
            target="antigravity-workspace",
            workspace=str(self.workdir),
            enable_fleet_monitor=True,
            provider_override="deepseek-account",
        )
        dest = Path(res["dest_dir"])
        self.assertTrue((dest / "plugin.json").is_file())
        self.assertTrue((dest / "mcp_config.json").is_file())
        self.assertTrue((dest / "dsh_bridge.config.json").is_file())
        self.assertTrue((dest / "fleet_hosts.json").is_file())

    def test_explore_write_roles_and_output_spillover_truncation(self) -> None:
        self._write_config({"output": {"max_return_chars": 200, "full_output_dir": str(self.tmp_dir / "spill")}})
        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                exp = bridge.tool_start({"prompt": "explore", "role": "explore", "cwd": str(self.workdir), "task_id": "t-roles"})
                self.assertEqual(exp["status"], "completed")
                self.assertEqual(json.loads(exp["final_text"])["perm"], "read-only")

            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "long_output", "DSH_HOME": str(self.dsh_home)}, clear=False):
                wr = bridge.tool_start({"prompt": "write doc", "role": "write", "cwd": str(self.workdir), "task_id": "t-roles"})
            self.assertEqual(wr["status"], "completed")
            self.assertTrue(wr.get("final_text_truncated"))
            self.assertTrue(wr["final_text"].startswith("BEGIN_"))
            self.assertTrue(wr["final_text"].endswith("_END"))
            full_path = Path(wr["full_output_path"])
            self.assertTrue(full_path.is_file())
            self.assertGreater(len(full_path.read_text(encoding="utf-8")), 1200)
        finally:
            bridge.shutdown()

    def test_dual_side_task_report_and_cli(self) -> None:
        agy_dir = self.tmp_dir / "agy_app_data"
        cid = "conv-test-1234"
        tpath = agy_dir / "brain" / cid / ".system_generated" / "logs" / "transcript.jsonl"
        tpath.parent.mkdir(parents=True, exist_ok=True)

        now = mod.utc_now()
        t_outside = mod.utc_iso(now - datetime.timedelta(hours=3))
        t_in = mod.utc_iso(now)
        rows = [
            {"step_index": 1, "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 500, "cache_read_tokens": 0, "output_tokens": 100, "created_at": t_outside},
            {"step_index": 2, "type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 100, "cache_read_tokens": 900, "output_tokens": 50, "created_at": t_in},
            {"step_index": 3, "type": "USER_INPUT", "content": "hi", "created_at": t_in},
        ]
        tpath.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

        self._write_config({"antigravity_app_data_dir": str(agy_dir)})
        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                # Same conversation has two different task_ids so auto scope selects task_window
                bridge.tool_start({"prompt": "other", "cwd": str(self.workdir), "task_id": "t-other", "conversation_id": cid})
                bridge.tool_start({"prompt": "target", "cwd": str(self.workdir), "task_id": "t-main", "conversation_id": cid})

            rep = bridge.tool_task_report({"task_id": "t-main", "conversation_id": cid})
            self.assertEqual(rep["comparison"]["scope_used"], "task_window")
            self.assertEqual(rep["antigravity"]["steps"], 1)
            self.assertEqual(rep["antigravity"]["blended_tokens"], 150)
            self.assertEqual(rep["dsh"]["turns"], 1)
            self.assertEqual(rep["dsh"]["blended_tokens"], 242)
            self.assertEqual(rep["comparison"]["blended_ratio_agy_to_dsh"], "1 : 1.61")

            rep_full = bridge.tool_task_report({"task_id": "t-main", "conversation_id": cid, "scope": "conversation"})
            self.assertEqual(rep_full["antigravity"]["steps"], 2)
            self.assertEqual(rep_full["antigravity"]["blended_tokens"], 750)
        finally:
            bridge.shutdown()

        import subprocess
        proc = subprocess.run(
            [
                sys.executable,
                str(REPO_ROOT / "scripts" / "task_report.py"),
                "--task-id",
                "t-main",
                "--conversation-id",
                cid,
                "--config",
                str(self.config_path),
                "--ledger",
                str(self.ledger_path),
                "--json",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cli_json = json.loads(proc.stdout)
        self.assertEqual(cli_json["dsh"]["blended_tokens"], 242)

    def test_session_isolation_cleanup_and_ttl_pruning(self) -> None:
        iso_dir = self.tmp_dir / "isolated_sessions"
        self._write_config({"sessions": {"isolate": True, "dir": str(iso_dir), "retention_days": 7, "delete_on_close": True, "auto_cleanup_fork_review": True}})
        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                res = bridge.tool_start({"prompt": "work", "cwd": str(self.workdir)})
            sid = res["session_id"]
            # Written strictly to isolated dir, never into dsh_home/sessions
            self.assertTrue((iso_dir / "fake-proj" / sid / "events.jsonl").is_file())
            self.assertFalse((self.dsh_home / "sessions" / "fake-proj" / sid).exists())

            # Forked review cleans up its temporary physical clone automatically
            with mock.patch.dict(os.environ, {"DSH_HOME": str(self.dsh_home)}, clear=False):
                forked = bridge.tool_fork_review({"session_id": sid, "prompt": "audit", "cwd": str(self.workdir)})
            self.assertEqual(forked["fork_mode"], "physical_clone")
            self.assertFalse((iso_dir / "fake-proj" / forked["session_id"]).exists())

            # Closing parent deletes its isolated session files
            closed = bridge.tool_close({"session_id": sid})
            self.assertTrue(closed["files_deleted"])
            self.assertFalse((iso_dir / "fake-proj" / sid).exists())

            # Safety guard refuses to delete anything inside dsh_home/sessions
            non_iso = self.dsh_home / "sessions" / "fake-proj" / "session-desktop-keep"
            non_iso.mkdir(parents=True, exist_ok=True)
            (non_iso / "events.jsonl").write_text("{}\n", encoding="utf-8")
            self.assertFalse(bridge._delete_isolated_session_files("session-desktop-keep"))
            self.assertTrue((non_iso / "events.jsonl").is_file())

            # TTL pruning deletes expired isolated sessions and preserves fresh ones
            old_dir = iso_dir / "slug-a" / "session-old"
            fresh_dir = iso_dir / "slug-a" / "session-fresh"
            old_dir.mkdir(parents=True, exist_ok=True)
            fresh_dir.mkdir(parents=True, exist_ok=True)
            old_ev = old_dir / "events.jsonl"
            fresh_ev = fresh_dir / "events.jsonl"
            old_ev.write_text("{}\n", encoding="utf-8")
            fresh_ev.write_text("{}\n", encoding="utf-8")
            old_ts = (mod.utc_now() - datetime.timedelta(days=10)).timestamp()
            os.utime(old_ev, (old_ts, old_ts))
            pruned = bridge.prune_expired_isolated_sessions()
            self.assertEqual(pruned, ["session-old"])
            self.assertFalse(old_dir.exists())
            self.assertTrue(fresh_dir.exists())
        finally:
            bridge.shutdown()

    def test_sanitize_outputs_and_custom_provider_and_doctor(self) -> None:
        raw = "ok https://github.com/a/b\nAuthorization: Bearer abcdef123456\napi_key=sk-1234567890abcdef"
        cleaned = mod.sanitize_text(raw)
        self.assertIn("https://github.com/a/b", cleaned)
        self.assertNotIn("abcdef123456", cleaned)
        self.assertNotIn("sk-1234567890abcdef", cleaned)

        patch_yaml = mod.build_runtime_patch_yaml(
            "deepseek-account",
            "local-v4",
            disable_multi_agent=True,
            sessions_root=Path("/tmp/dsh-iso"),
            custom_provider={"enabled": True, "name": "local-vllm", "base_url": "http://127.0.0.1:8000/v1", "api_key_env": "MY_KEY"},
        )
        self.assertIn("id: llm-pi-ai", patch_yaml)
        self.assertIn("local-vllm", patch_yaml)
        self.assertIn("id: session-persistence-jsonl", patch_yaml)
        self.assertIn("/tmp/dsh-iso", patch_yaml)

        bridge = self._make_bridge()
        try:
            with mock.patch.dict(os.environ, {"FAKE_DSH_BEHAVIOR": "secret_leak", "DSH_HOME": str(self.dsh_home)}, clear=False):
                res = bridge.tool_start({"prompt": "leak", "cwd": str(self.workdir)})
            self.assertEqual(res["status"], "completed")
            self.assertNotIn("super_secret_token_123456", res["final_text"])
            self.assertNotIn("deadbeef12345", res["final_text"])
            self.assertNotIn("signature12345", res["final_text"])
            self.assertIn("https://github.com/MicroLao-929/DSH-Bridge", res["final_text"])

            st = bridge.tool_status()
            self.assertTrue(st["doctor"]["ok"])
        finally:
            bridge.shutdown()

        import subprocess
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "setup.py"), "--doctor"],
            env={**os.environ, "DSH_BRIDGE_CONFIG": str(self.config_path), "DSH_BRIDGE_CMD_JSON": json.dumps([sys.executable, str(self.fake_cli)])},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
