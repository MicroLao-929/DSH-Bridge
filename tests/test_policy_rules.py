#!/usr/bin/env python3
"""Offline regression tests for DSH-Bridge v0.3.1 policy rules and manifests."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_PATH = REPO_ROOT / "rules" / "AGENTS.md"
SKILL_PATH = REPO_ROOT / "skills" / "dsh-collab" / "SKILL.md"
PLUGIN_PATH = REPO_ROOT / "plugin.json"
EXTENSION_PATH = REPO_ROOT / "gemini-extension.json"

LEGACY_OPT_IN_PHRASE = "unprompted without user request/approval"


class TestPolicyRules(unittest.TestCase):
    def _read_policy_files(self) -> dict[str, str]:
        self.assertTrue(RULES_PATH.is_file(), f"Missing policy file: {RULES_PATH}")
        self.assertTrue(SKILL_PATH.is_file(), f"Missing skill file: {SKILL_PATH}")
        return {
            "rules": RULES_PATH.read_text(encoding="utf-8"),
            "skill": SKILL_PATH.read_text(encoding="utf-8"),
        }

    def test_policy_files_exist_and_remove_legacy_opt_in_gate(self) -> None:
        contents = self._read_policy_files()
        for name, text in contents.items():
            with self.subTest(file=name):
                self.assertNotIn(LEGACY_OPT_IN_PHRASE, text)
                self.assertNotIn("Only delegate via `dsh_start`", text)
                self.assertNotIn("only delegate via `dsh_start`", text.lower())
                self.assertNotIn("when the user requested DSH", text)

    def test_default_auto_offload_is_documented(self) -> None:
        for name, text in self._read_policy_files().items():
            with self.subTest(file=name):
                self.assertIn("Default Auto-Offload", text)
                self.assertIn("default execution engine", text.lower())
                self.assertIn("doctor.ok == true", text)
                self.assertIn("DSH", text)
                self.assertIn("DeepSeek", text)
                for role in ("explore", "code", "write", "review", "brainstorm"):
                    self.assertIn(role, text)
                for trigger in (
                    "deepseek-flash",
                    "deepseek-reasoner",
                    "read-only",
                    "workspace-write",
                    "paper/PDF",
                    "codebase surveys",
                    "call-chain",
                    "log analysis",
                    "multi-file",
                    "build/test loops",
                    "technical translations",
                    "literature summaries",
                    "dsh_fork_review",
                ):
                    self.assertIn(trigger.lower(), text.lower())

    def test_plan_execute_delegation_discipline_is_documented(self) -> None:
        for name, text in self._read_policy_files().items():
            with self.subTest(file=name):
                self.assertIn("Plan/Execute", text)
                self.assertIn("Anti-Bypass", text)
                self.assertIn("DSH-Delegation Plan", text)
                self.assertIn("MUST NOT embed", text)
                self.assertIn("edit_file", text)
                self.assertIn("5-Element Contract", text)
                for step in (
                    "dsh_start",
                    "dsh_wait",
                    "dsh_fork_review",
                    "dsh_close",
                    "dsh_task_report",
                ):
                    self.assertIn(step, text)

    def test_remote_workspace_and_direct_edit_whitelist(self) -> None:
        for name, text in self._read_policy_files().items():
            with self.subTest(file=name):
                self.assertIn("remote Linux", text)
                self.assertIn("Direct-Edit Whitelist", text)
                self.assertIn("<= ~15 lines", text)
                self.assertIn("15 lines", text)
                self.assertIn("doctor.ok == false", text)
                self.assertIn("2-Steer Takeover Redline", text)
                self.assertIn("Pure Q&A", text)

    def test_preserved_hard_safety_guardrails(self) -> None:
        for name, text in self._read_policy_files().items():
            with self.subTest(file=name):
                self.assertIn("hard_budget_stop", text)
                self.assertIn("allow_24h_overage", text)
                self.assertIn("allow_heavy_turn", text)
                self.assertIn("allow_escalated", text)
                self.assertIn("unattended overnight/scheduled loops", text)
                self.assertIn("destructive/irreversible", text)
                self.assertIn("Tiered Dual-Review", text)
                self.assertIn("2-Steer Takeover Redline", text)
                self.assertIn("Adaptive Wait", text)
                self.assertIn("isolat", text.lower())
                self.assertIn("sanitiz", text.lower())
                self.assertIn("dsh_task_report", text)
                self.assertIn("wait_seconds", text)

    def test_manifests_are_valid_json_with_matching_v031_version(self) -> None:
        for path in (PLUGIN_PATH, EXTENSION_PATH):
            with self.subTest(file=path.name):
                self.assertTrue(path.is_file(), f"Missing manifest: {path}")
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsInstance(data, dict)
                self.assertEqual(data.get("version"), "0.3.1")

        plugin = json.loads(PLUGIN_PATH.read_text(encoding="utf-8"))
        extension = json.loads(EXTENSION_PATH.read_text(encoding="utf-8"))
        self.assertEqual(plugin["version"], extension["version"])
        self.assertEqual(plugin["version"], "0.3.1")

    def test_docs_reference_v031_auto_offload_and_plan_execute(self) -> None:
        for name in ("README.md", "README.zh-CN.md"):
            with self.subTest(file=name):
                text = (REPO_ROOT / name).read_text(encoding="utf-8")
                self.assertIn("0.3.1", text)
                self.assertIn("Default Auto-Offload", text)
                self.assertIn("Plan/Execute", text)
                self.assertIn("DSH-Delegation Plan", text)
                self.assertIn("dsh_task_report", text)


if __name__ == "__main__":
    unittest.main()
