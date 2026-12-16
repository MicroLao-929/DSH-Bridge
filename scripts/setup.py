#!/usr/bin/env python3
"""Interactive & non-interactive installer wizard for DSH-Bridge."""

from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT / "server") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "server"))

from dsh_bridge_mcp import (  # noqa: E402
    DEFAULT_CONFIG,
    DSHBridge,
    detect_default_provider,
    resolve_dsh_base_cmd,
    resolve_dsh_home,
)

PLUGIN_COPY_ITEMS = [
    "plugin.json",
    "gemini-extension.json",
    "config.example.json",
    "fleet_hosts.example.json",
    "LICENSE",
    "README.md",
    "README.zh-CN.md",
    "assets",
    "rules",
    "skills",
    "server",
    "scripts",
]


def _detect_dsh() -> Tuple[List[str], Optional[str]]:
    cmd = resolve_dsh_base_cmd()
    version: Optional[str] = None
    try:
        proc = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=10, check=False)
        out = (proc.stdout or proc.stderr or "").strip()
        if proc.returncode == 0 and out:
            version = out.splitlines()[0]
    except Exception:
        pass
    return cmd, version


def _resolve_python_executable() -> str:
    cur = sys.executable
    if cur and "WindowsApps" not in cur:
        return cur
    for cand in ("python3", "python"):
        found = shutil.which(cand)
        if found and "WindowsApps" not in found:
            return found
    dsh_py = Path.home() / ".dsh" / "dsh-runtimes" / "dsh-primary-runtime" / "dependencies" / "python" / "python.exe"
    if dsh_py.is_file():
        return str(dsh_py)
    return cur or ("python" if os.name == "nt" else "python3")


def _build_mcp_entry(target_dir: Path, dsh_cmd: List[str]) -> Dict[str, Any]:
    server_script = str((target_dir / "server" / "dsh_bridge_mcp.py").resolve())
    py_exe = _resolve_python_executable()
    env: Dict[str, str] = {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    if dsh_cmd and dsh_cmd != ["dsh"]:
        env["DSH_BRIDGE_CMD_JSON"] = json.dumps(dsh_cmd)
    return {
        "command": py_exe,
        "args": ["-u", server_script],
        "env": env,
    }


def _merge_json_mcp_server(json_path: Path, entry: Dict[str, Any]) -> None:
    data: Dict[str, Any] = {}
    if json_path.is_file():
        try:
            loaded = json.loads(json_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        servers = {}
        data["mcpServers"] = servers
    servers["dsh-bridge"] = entry
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _copy_plugin_files(dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    for item in PLUGIN_COPY_ITEMS:
        src = REPO_ROOT / item
        dst = dest_dir / item
        if not src.exists():
            continue
        if src.is_dir():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        else:
            shutil.copy2(src, dst)


def _write_fleet_launcher(dest_dir: Path, port: int) -> None:
    hosts_file = dest_dir / "fleet_hosts.json"
    example_file = dest_dir / "fleet_hosts.example.json"
    if not hosts_file.is_file() and example_file.is_file():
        shutil.copy2(example_file, hosts_file)

    py_exe = _resolve_python_executable()
    script_path = dest_dir / "scripts" / "fleet_monitor_server.py"
    if os.name == "nt":
        launcher = dest_dir / "start_fleet_monitor.cmd"
        launcher.write_text(
            f'@echo off\n"{py_exe}" "{script_path}" --config "{hosts_file}" --port {port}\n',
            encoding="utf-8",
        )
    else:
        launcher = dest_dir / "start_fleet_monitor.sh"
        launcher.write_text(
            f'#!/usr/bin/env bash\nexec "{py_exe}" "{script_path}" --config "{hosts_file}" --port {port} "$@"\n',
            encoding="utf-8",
        )
        launcher.chmod(0o755)


def install_bridge(
    *,
    target: str,
    workspace: Optional[str] = None,
    enable_fleet_monitor: bool = False,
    provider_override: Optional[str] = None,
) -> Dict[str, Any]:
    dsh_cmd, dsh_version = _detect_dsh()
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    dsh_home = resolve_dsh_home(cfg)
    detected_provider = detect_default_provider(dsh_home)
    cfg["provider"] = provider_override or detected_provider
    if enable_fleet_monitor:
        cfg["fleet_monitor"]["enabled"] = True

    if target == "antigravity-global":
        dest_dir = Path.home() / ".gemini" / "config" / "plugins" / "dsh-bridge"
        _copy_plugin_files(dest_dir)
    elif target == "antigravity-workspace":
        ws_root = Path(workspace or os.getcwd()).expanduser().resolve()
        dest_dir = ws_root / ".agents" / "plugins" / "dsh-bridge"
        _copy_plugin_files(dest_dir)
    elif target == "gemini-cli":
        dest_dir = REPO_ROOT
    else:
        dest_dir = REPO_ROOT

    cfg_path = dest_dir / "dsh_bridge.config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    mcp_entry = _build_mcp_entry(dest_dir, dsh_cmd)
    if target in ("antigravity-global", "antigravity-workspace", "in-place"):
        # Antigravity plugins auto-load <plugin_dir>/mcp_config.json without duplicating global mcp_config.json.
        mcp_json = dest_dir / "mcp_config.json"
        _merge_json_mcp_server(mcp_json, mcp_entry)
    elif target == "gemini-cli":
        settings_json = Path.home() / ".gemini" / "settings.json"
        _merge_json_mcp_server(settings_json, mcp_entry)

    if enable_fleet_monitor:
        _write_fleet_launcher(dest_dir, port=8788)

    return {
        "target": target,
        "dest_dir": str(dest_dir),
        "config_path": str(cfg_path),
        "dsh_cmd": dsh_cmd,
        "dsh_version": dsh_version,
        "provider": cfg["provider"],
        "fleet_monitor_enabled": enable_fleet_monitor,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="DSH-Bridge installer wizard")
    parser.add_argument(
        "--target",
        choices=["antigravity-global", "antigravity-workspace", "gemini-cli", "in-place"],
        default="antigravity-global",
    )
    parser.add_argument("--workspace", default="")
    parser.add_argument("--provider", default="")
    parser.add_argument("--enable-fleet-monitor", action="store_true")
    parser.add_argument("--doctor", action="store_true", help="Run 0-token health diagnostics and exit")
    parser.add_argument("--yes", action="store_true", help="Run non-interactively with recommended defaults")
    args = parser.parse_args()

    if args.doctor:
        bridge = DSHBridge(start_watchdog=False)
        try:
            report = bridge.run_doctor()
        finally:
            bridge.shutdown()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(0 if report.get("ok") else 1)

    target = args.target
    if not args.yes and sys.stdin.isatty():
        print("=== DSH-Bridge Setup ===")
        print("Targets: 1) antigravity-global  2) antigravity-workspace  3) gemini-cli  4) in-place")
        raw = input(f"Select target [{target}]: ").strip()
        mapping = {"1": "antigravity-global", "2": "antigravity-workspace", "3": "gemini-cli", "4": "in-place"}
        if raw in mapping:
            target = mapping[raw]
        elif raw in mapping.values():
            target = raw

    res = install_bridge(
        target=target,
        workspace=args.workspace or None,
        enable_fleet_monitor=args.enable_fleet_monitor,
        provider_override=args.provider or None,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
