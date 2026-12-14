#!/usr/bin/env python3
"""Zero-token CLI utility to inspect dual-side (Antigravity vs DSH) token usage per task or conversation."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "server") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "server"))

from dsh_bridge_mcp import DSHBridge  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="0-token dual-side (Antigravity vs DSH) token report")
    parser.add_argument("--task-id", default="", help="Task ID passed to dsh_start")
    parser.add_argument("--conversation-id", default="", help="Antigravity conversation ID")
    parser.add_argument("--scope", choices=["auto", "task_window", "conversation"], default="auto")
    parser.add_argument("--since", default="", help="ISO-8601 start timestamp filter")
    parser.add_argument("--until", default="", help="ISO-8601 end timestamp filter")
    parser.add_argument("--config", default="", help="Optional path to dsh_bridge.config.json")
    parser.add_argument("--ledger", default="", help="Optional path to dsh_bridge_ledger.jsonl")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    args = parser.parse_args()

    bridge = DSHBridge(
        config_path=Path(args.config).expanduser() if args.config else None,
        ledger_path=Path(args.ledger).expanduser() if args.ledger else None,
        start_watchdog=False,
    )
    try:
        report = bridge.tool_task_report(
            {
                "task_id": args.task_id or None,
                "conversation_id": args.conversation_id or None,
                "scope": args.scope,
                "since": args.since or None,
                "until": args.until or None,
            }
        )
    finally:
        bridge.shutdown()

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    agy = report["antigravity"]
    dsh = report["dsh"]
    cmp_ = report["comparison"]

    print("=== Dual-Side Token Report (0 LLM Cost) ===")
    if report.get("task_id"):
        print(f"Task ID         : {report['task_id']}")
    print(f"Conversation ID : {report.get('conversation_id') or '(unknown)'}")
    print(f"Scope           : {cmp_['scope_used']}")
    print("")
    print(f"{'Side':<14} {'Steps/Turns':>11} {'Uncached In':>13} {'Cached In':>13} {'Output':>10} {'Blended':>12} {'Total':>13} {'Cache Hit':>10}")
    print("-" * 102)
    print(
        f"{'Antigravity':<14} {agy['steps']:>11} {agy['uncached_input']:>13,} {agy['cached_input']:>13,} "
        f"{agy['output']:>10,} {agy['blended_tokens']:>12,} {agy['total_tokens']:>13,} {agy['cache_hit_pct']:>9.1f}%"
    )
    print(
        f"{'DSH':<14} {dsh['turns']:>11} {dsh['uncached_input']:>13,} {dsh['cached_input']:>13,} "
        f"{dsh['output']:>10,} {dsh['blended_tokens']:>12,} {dsh['total_tokens']:>13,} {dsh['cache_hit_pct']:>9.1f}%"
    )
    print("")
    print(f"Blended Ratio (Antigravity : DSH) : {cmp_['blended_ratio_agy_to_dsh']}  (DSH share: {cmp_['dsh_share_blended_pct']}%)")
    print(f"Total Ratio   (Antigravity : DSH) : {cmp_['total_ratio_agy_to_dsh']}  (DSH share: {cmp_['dsh_share_total_pct']}%)")
    print(f"DSH Estimated Cost (USD)          : ${dsh['est_cost_usd']:.6f}")


if __name__ == "__main__":
    main()
