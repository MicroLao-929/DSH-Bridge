#!/usr/bin/env python3
"""Zero-dependency local HTTP daemon polling Ascend NPU / NVIDIA GPU servers for 0-token agent checks."""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent


def _parse_npu_smi(output: str) -> Dict[str, Any]:
    devices = []
    for line in output.splitlines():
        if "910" in line or "310" in line or "Ascend" in line:
            devices.append(line.strip())
    return {"raw_preview": output.splitlines()[:25], "matched_lines": len(devices)}


def _parse_nvidia_smi(output: str) -> Dict[str, Any]:
    gpus: List[Dict[str, str]] = []
    for line in output.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 5:
            gpus.append(
                {
                    "index": parts[0],
                    "name": parts[1],
                    "util_pct": parts[2],
                    "mem_used_mb": parts[3],
                    "mem_total_mb": parts[4],
                }
            )
    return {"gpus": gpus}


class FleetMonitorState:
    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path
        self.lock = threading.Lock()
        self.snapshot: Dict[str, Any] = {
            "updated_at": None,
            "servers": [],
        }

    def load_config(self) -> Dict[str, Any]:
        if not self.config_path.is_file():
            return {"port": 8788, "poll_interval_seconds": 15, "hosts": []}
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def poll_once(self) -> Dict[str, Any]:
        cfg = self.load_config()
        hosts = cfg.get("hosts") or []
        results: List[Dict[str, Any]] = []
        for host in hosts:
            name = str(host.get("name") or host.get("ssh") or "unknown")
            htype = str(host.get("type") or "ascend-npu")
            ssh_target = str(host.get("ssh") or "").strip()
            if not ssh_target:
                continue
            remote_cmd = (
                "nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits"
                if htype == "nvidia-gpu"
                else "npu-smi info"
            )
            entry: Dict[str, Any] = {"name": name, "type": htype, "ssh": ssh_target, "ok": False}
            try:
                proc = subprocess.run(
                    ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", ssh_target, remote_cmd],
                    capture_output=True,
                    text=True,
                    timeout=12,
                    check=False,
                )
                if proc.returncode == 0:
                    entry["ok"] = True
                    entry["summary"] = (
                        _parse_nvidia_smi(proc.stdout)
                        if htype == "nvidia-gpu"
                        else _parse_npu_smi(proc.stdout)
                    )
                else:
                    entry["error"] = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:300]
            except Exception as exc:
                entry["error"] = str(exc)
            results.append(entry)

        snap = {
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z"),
            "servers": results,
        }
        with self.lock:
            self.snapshot = snap
        return snap


def make_handler(state: FleetMonitorState) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/api/agent/servers", "/health"):
                with state.lock:
                    payload = state.snapshot if self.path == "/api/agent/servers" else {"status": "ok"}
                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description="0-token local NPU/GPU fleet monitor server for DSH-Bridge")
    parser.add_argument("--config", default=str(REPO_ROOT / "fleet_hosts.json"))
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    state = FleetMonitorState(Path(args.config).expanduser())
    cfg = state.load_config()
    port = args.port or int(cfg.get("port") or 8788)
    interval = max(5, int(cfg.get("poll_interval_seconds") or 15))

    def _poller() -> None:
        while True:
            try:
                state.poll_once()
            except Exception:
                pass
            time.sleep(interval)

    threading.Thread(target=_poller, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    print(f"DSH-Bridge fleet monitor listening on http://127.0.0.1:{port}/api/agent/servers", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
