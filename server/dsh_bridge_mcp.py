#!/usr/bin/env python3
"""Zero-dependency Python MCP stdio server bridging Gemini / Antigravity to DeepSeek Harness (dsh headless)."""

from __future__ import annotations

import copy
import ctypes
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
ADAPTIVE_WAIT_SCHEDULE = (120.0, 180.0, 240.0, 300.0)
KV_WARM_TTL_MINUTES = 50.0
KV_EXPIRED_MINUTES = 60.0
HEAVY_CONTEXT_THRESHOLD = 250_000
HEAVY_TURN_THRESHOLD = 200_000

DEFAULT_CONFIG: Dict[str, Any] = {
    "provider": "auto",
    "dsh_home": "",
    "antigravity_app_data_dir": "",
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
    "output": {
        "max_return_chars": 4000,
        "full_output_dir": "",
    },
    "sessions": {
        "isolate": True,
        "dir": "",
        "retention_days": 7,
        "delete_on_close": True,
        "auto_cleanup_fork_review": True,
    },
    "security": {
        "sanitize_outputs": True,
    },
    "custom_provider": {
        "enabled": False,
        "name": "local-openai",
        "base_url": "",
        "api_key_env": "DSH_API_KEY",
        "context_window": 262144,
        "max_tokens": 32768,
    },
    "extra_patches": [],
    "auto_compact": {
        "enabled": True,
        "idle_minutes": 40.0,
        "max_idle_minutes": 52.0,
        "min_context_tokens": 200_000,
        "poll_seconds": 60.0,
    },
    "fleet_monitor": {
        "enabled": False,
        "type": "npu-top",
        "url": "http://127.0.0.1:8788",
    },
    "disable_multi_agent": True,
}

# Approximate DeepSeek list rates ($ / 1M tokens) used only for local ledger estimation.
MODEL_PRICING_PER_M: Dict[str, Tuple[float, float, float]] = {
    # (uncached_input, cached_input, output)
    "deepseek-chat": (0.27, 0.07, 1.10),
    "deepseek-flash": (0.27, 0.07, 1.10),
    "deepseek-reasoner": (0.55, 0.14, 2.19),
}


def utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def utc_iso(dt: Optional[datetime.datetime] = None) -> str:
    target = dt or utc_now()
    return target.isoformat().replace("+00:00", "Z")


def parse_iso(ts: Optional[str]) -> Optional[datetime.datetime]:
    if not ts:
        return None
    try:
        clean = ts.strip()
        if clean.endswith("Z"):
            clean = clean[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(clean)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def log_err(msg: str) -> None:
    try:
        sys.stderr.write(f"[dsh-bridge] {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


def _parse_bool_env(val: Optional[str], default: bool) -> bool:
    if val is None:
        return default
    norm = val.strip().lower()
    if norm in ("1", "true", "yes", "on"):
        return True
    if norm in ("0", "false", "no", "off"):
        return False
    return default


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def resolve_config_path(explicit_path: Optional[Path] = None) -> Optional[Path]:
    if explicit_path and explicit_path.is_file():
        return explicit_path
    env_path = os.environ.get("DSH_BRIDGE_CONFIG", "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p
    local_cfg = REPO_ROOT / "dsh_bridge.config.json"
    if local_cfg.is_file():
        return local_cfg
    return None


def resolve_default_ledger_path() -> Path:
    env_ledger = os.environ.get("DSH_BRIDGE_LEDGER", "").strip()
    if env_ledger:
        return Path(env_ledger).expanduser()
    plugin_data = os.environ.get("PLUGIN_DATA", "").strip()
    if plugin_data:
        return Path(plugin_data).expanduser() / "dsh_bridge_ledger.jsonl"
    return REPO_ROOT / ".dsh_bridge_ledger.jsonl"


def load_bridge_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    resolved = resolve_config_path(config_path)
    if resolved is not None:
        try:
            loaded = json.loads(resolved.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = _deep_merge(cfg, loaded)
        except Exception as exc:
            log_err(f"Failed to parse config at {resolved}: {exc}")

    # Environment variable overrides
    if os.environ.get("DSH_BRIDGE_PROVIDER"):
        cfg["provider"] = os.environ["DSH_BRIDGE_PROVIDER"].strip()
    if os.environ.get("DSH_BRIDGE_DSH_HOME"):
        cfg["dsh_home"] = os.environ["DSH_BRIDGE_DSH_HOME"].strip()
    if os.environ.get("DSH_BRIDGE_AGY_APP_DATA_DIR"):
        cfg["antigravity_app_data_dir"] = os.environ["DSH_BRIDGE_AGY_APP_DATA_DIR"].strip()

    for role in ("explore", "code", "write", "review", "brainstorm"):
        upper = role.upper()
        m_env = os.environ.get(f"DSH_BRIDGE_{upper}_MODEL")
        e_env = os.environ.get(f"DSH_BRIDGE_{upper}_EFFORT")
        if m_env:
            cfg["roles"][role]["model"] = m_env.strip()
        if e_env:
            cfg["roles"][role]["effort"] = e_env.strip()

    int_limits = (
        ("DSH_BRIDGE_MAX_24H_TOKENS", "max_24h_blended_tokens"),
        ("DSH_BRIDGE_MAX_TURN_BLENDED_TOKENS", "max_turn_blended_tokens"),
        ("DSH_BRIDGE_MAX_HEAVY_TURNS_24H", "max_heavy_turns_24h"),
        ("DSH_BRIDGE_MAX_ESCALATED_24H", "max_escalated_24h"),
    )
    for env_k, cfg_k in int_limits:
        raw = os.environ.get(env_k)
        if raw:
            try:
                cfg["limits"][cfg_k] = int(raw)
            except ValueError:
                pass

    raw_cost = os.environ.get("DSH_BRIDGE_MAX_24H_COST_USD")
    if raw_cost:
        try:
            cfg["limits"]["max_24h_cost_usd"] = float(raw_cost)
        except ValueError:
            pass

    raw_max_chars = os.environ.get("DSH_BRIDGE_MAX_RETURN_CHARS")
    if raw_max_chars:
        try:
            cfg["output"]["max_return_chars"] = int(raw_max_chars)
        except ValueError:
            pass
    if os.environ.get("DSH_BRIDGE_FULL_OUTPUT_DIR"):
        cfg["output"]["full_output_dir"] = os.environ["DSH_BRIDGE_FULL_OUTPUT_DIR"].strip()

    cfg["auto_compact"]["enabled"] = _parse_bool_env(
        os.environ.get("DSH_BRIDGE_AUTO_COMPACT"), bool(cfg["auto_compact"].get("enabled", True))
    )
    cfg["fleet_monitor"]["enabled"] = _parse_bool_env(
        os.environ.get("DSH_BRIDGE_FLEET_ENABLED"), bool(cfg["fleet_monitor"].get("enabled", False))
    )
    if os.environ.get("DSH_BRIDGE_FLEET_URL"):
        cfg["fleet_monitor"]["url"] = os.environ["DSH_BRIDGE_FLEET_URL"].strip()
    cfg["disable_multi_agent"] = _parse_bool_env(
        os.environ.get("DSH_BRIDGE_DISABLE_MULTI_AGENT"), bool(cfg.get("disable_multi_agent", True))
    )
    cfg["sessions"]["isolate"] = _parse_bool_env(
        os.environ.get("DSH_BRIDGE_ISOLATE_SESSIONS"), bool(cfg["sessions"].get("isolate", True))
    )
    if os.environ.get("DSH_BRIDGE_SESSIONS_DIR"):
        cfg["sessions"]["dir"] = os.environ["DSH_BRIDGE_SESSIONS_DIR"].strip()
    raw_ret = os.environ.get("DSH_BRIDGE_SESSION_RETENTION_DAYS")
    if raw_ret:
        try:
            cfg["sessions"]["retention_days"] = int(raw_ret)
        except ValueError:
            pass
    cfg["security"]["sanitize_outputs"] = _parse_bool_env(
        os.environ.get("DSH_BRIDGE_SANITIZE_OUTPUTS"), bool(cfg["security"].get("sanitize_outputs", True))
    )
    return cfg


def resolve_isolated_sessions_dir(cfg: Dict[str, Any], ledger_path: Path) -> Path:
    raw = str((cfg.get("sessions") or {}).get("dir") or "").strip()
    if raw:
        return Path(raw).expanduser()
    return ledger_path.parent / "dsh_sessions"


_SECRET_LINE_RE = re.compile(
    r"(?i)(?:authorization\s*:|bearer\s+[A-Za-z0-9._+/=-]{8,}|api[_-]?key\s*[:=]|"
    r"password\s*[:=]|cookie\s*[:=]|(?:^|[^A-Za-z0-9_])token\s*[:=]|"
    r"private[_ -]?key|-----BEGIN\b|\b(?:ghp|gho|github_pat)_[A-Za-z0-9_-]{8,}|\bsk-[A-Za-z0-9_-]{12,})"
)
_SIGNED_URL_RE = re.compile(
    r"(?i)https?://[^\s\"'<>]+\?(?:[^\s\"'<>]*(?:sig|signature|token|key|auth|x-amz-)=)[^\s\"'<>]+"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")


def sanitize_text(text: Any) -> str:
    """Redact credentials, signed URLs, and JWTs from DSH outputs and error messages."""
    if text is None:
        return ""
    safe_lines: List[str] = []
    for line in str(text).splitlines():
        if _SECRET_LINE_RE.search(line):
            safe_lines.append("[redacted-sensitive-line]")
        else:
            cleaned = _SIGNED_URL_RE.sub("[redacted-signed-url]", line)
            cleaned = _JWT_RE.sub("[redacted-jwt]", cleaned)
            safe_lines.append(cleaned)
    return "\n".join(safe_lines)


def resolve_dsh_home(cfg: Dict[str, Any]) -> Path:
    raw = str(cfg.get("dsh_home") or "").strip() or os.environ.get("DSH_HOME", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".dsh"


def detect_default_provider(dsh_home: Path) -> str:
    """Inspect ~/.dsh/profiles/desktop/cordis.patch.yml for configured provider."""
    patch_file = dsh_home / "profiles" / "desktop" / "cordis.patch.yml"
    if patch_file.is_file():
        try:
            txt = patch_file.read_text(encoding="utf-8", errors="ignore")
            m = re.search(
                r"id:\s*agent-default-model.*?provider:\s*['\"]?([A-Za-z0-9_-]+)",
                txt,
                flags=re.DOTALL,
            )
            if m:
                return m.group(1)
        except Exception:
            pass
    if os.environ.get("DEEPSEEK_API_KEY", "").strip():
        return "deepseek-official"
    if (dsh_home / "electron-user-data").is_dir() or (dsh_home / ".credentials.yaml").is_file():
        return "deepseek-account"
    return "deepseek-official"


def resolve_dsh_base_cmd() -> List[str]:
    """Locate the dsh CLI command across PATH and known desktop installations."""
    raw_json = os.environ.get("DSH_BRIDGE_CMD_JSON", "").strip()
    if raw_json:
        try:
            parsed = json.loads(raw_json)
            if isinstance(parsed, list) and parsed and all(isinstance(x, str) for x in parsed):
                return parsed
        except Exception as exc:
            log_err(f"Invalid DSH_BRIDGE_CMD_JSON: {exc}")

    which_dsh = shutil.which("dsh")
    if which_dsh:
        return [which_dsh]

    if os.name == "nt":
        candidates = [
            Path(r"D:\DSH\resources\runtime\cli\bin\dsh.cmd"),
            Path(r"D:\DSH\DSH NEXT\resources\runtime\cli\bin\dsh.cmd"),
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd",
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "DSH NEXT" / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd",
            Path(os.environ.get("ProgramFiles", "")) / "DeepSeek Harness" / "resources" / "runtime" / "cli" / "bin" / "dsh.cmd",
        ]
        for cand in candidates:
            if cand.is_file():
                return [str(cand)]
    else:
        unix_candidates = [
            Path.home() / ".dsh" / "bin" / "dsh",
            Path("/usr/local/bin/dsh"),
            Path("/opt/dsh/resources/runtime/cli/bin/dsh"),
        ]
        for cand in unix_candidates:
            if cand.is_file():
                return [str(cand)]

    return ["dsh"]


def resolve_dsh_launch(base_cmd: List[str]) -> Tuple[List[str], Dict[str, str]]:
    """Unwrap Windows dsh.cmd Electron wrapper directly to exe + cli.js when available."""
    if not base_cmd:
        return ["dsh"], {}
    first = Path(base_cmd[0])
    extra = base_cmd[1:]
    if os.name == "nt" and first.suffix.lower() in (".cmd", ".bat") and first.is_file():
        # Typical layout: <root>/resources/runtime/cli/bin/dsh.cmd
        try:
            resources_dir = first.resolve().parent.parent.parent.parent
            root_dir = resources_dir.parent
            cli_js = resources_dir / "app.asar" / "dsh" / "node_modules" / "@deepseek-ai" / "dsh-desktop-host" / "lib" / "cli.js"
            for exe_name in ("DeepSeek Harness.exe", "DSH NEXT.exe", "dsh.exe"):
                exe_path = root_dir / exe_name
                if exe_path.is_file() and (cli_js.is_file() or (resources_dir / "app.asar").is_file()):
                    return (
                        [str(exe_path), "--expose-internals", str(cli_js)] + extra,
                        {"ELECTRON_RUN_AS_NODE": "1"},
                    )
        except Exception:
            pass
        return ["cmd.exe", "/c", str(first)] + extra, {}
    return base_cmd, {}


def build_runtime_patch_yaml(
    provider: str,
    model: str,
    disable_multi_agent: bool = True,
    sessions_root: Optional[Path] = None,
    custom_provider: Optional[Dict[str, Any]] = None,
) -> str:
    """Build a Cordis --patch YAML for auth, session isolation, custom providers, and nested-subagent safety."""
    lines: List[str] = []
    effective_provider = provider
    cp = custom_provider or {}
    if cp.get("enabled") and str(cp.get("base_url") or "").strip():
        cp_name = str(cp.get("name") or "local-openai").strip()
        effective_provider = cp_name
        base_url = str(cp["base_url"]).strip()
        api_key_env = str(cp.get("api_key_env") or "DSH_API_KEY").strip()
        ctx_win = int(cp.get("context_window") or 262144)
        max_tok = int(cp.get("max_tokens") or 32768)
        eff_model = model or "default"
        lines.extend(
            [
                "- id: llm-pi-ai",
                "  config:",
                "    providers:",
                f"      {cp_name}:",
                f"        displayName: {json.dumps(cp_name)}",
                "        api: openai-completions",
                f"        baseURL: {json.dumps(base_url)}",
                f"        apiKeyEnv: {json.dumps(api_key_env)}",
                "        models:",
                f"          - id: {json.dumps(eff_model)}",
                f"            name: {json.dumps(eff_model)}",
                f"            contextWindow: {ctx_win}",
                f"            maxTokens: {max_tok}",
                "            input: [text]",
            ]
        )
    elif provider == "deepseek-account":
        lines.extend(
            [
                "- id: credentials",
                "  disabled: false",
                "- id: authorization",
                "  disabled: false",
                "- id: deepseek-account",
                "  disabled: false",
            ]
        )

    if model and model != "auto":
        lines.extend(
            [
                "- id: agent-default-model",
                "  config:",
                f"    provider: {json.dumps(effective_provider)}",
                f"    model: {json.dumps(model)}",
            ]
        )
    elif effective_provider:
        lines.extend(
            [
                "- id: agent-default-model",
                "  config:",
                f"    provider: {json.dumps(effective_provider)}",
            ]
        )

    if sessions_root is not None:
        lines.extend(
            [
                "- id: session-persistence-jsonl",
                "  config:",
                f"    root: {json.dumps(sessions_root.as_posix())}",
            ]
        )

    if disable_multi_agent:
        for plugin_id in ("subagent", "tool-subagent", "tool-subagent-fork", "tool-agent-team"):
            lines.append(f"- id: {plugin_id}")
            lines.append("  disabled: true")

    if not lines:
        return "[]\n"
    return "\n".join(lines) + "\n"


def sandbox_to_dsh_flags(sandbox_mode: str) -> Tuple[str, str]:
    """Map bridge role/sandbox mode to DSH (--permission-mode, --approval-policy)."""
    mode = (sandbox_mode or "workspace-write").strip().lower()
    if mode == "read-only":
        return "read-only", "never"
    if mode == "danger-full-access":
        return "danger-full-access", "never"
    return "workspace-write", "never"


class WinJobObject:
    """Assigns child processes to a Win32 Job Object with KILL_ON_JOB_CLOSE."""

    def __init__(self) -> None:
        self._handle: Optional[int] = None
        if os.name != "nt":
            return
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = k32.CreateJobObjectW(None, None)
            if not handle:
                return

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_uint64),
                    ("WriteOperationCount", ctypes.c_uint64),
                    ("OtherOperationCount", ctypes.c_uint64),
                    ("ReadTransferCount", ctypes.c_uint64),
                    ("WriteTransferCount", ctypes.c_uint64),
                    ("OtherTransferCount", ctypes.c_uint64),
                ]

            class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32),
                ]

            class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info))
            if ok:
                self._handle = handle
            else:
                k32.CloseHandle(handle)
        except Exception:
            self._handle = None

    def assign(self, proc: subprocess.Popen[str]) -> bool:
        if os.name != "nt" or not self._handle:
            return False
        try:
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            return bool(k32.AssignProcessToJobObject(self._handle, int(proc._handle)))  # type: ignore[attr-defined]
        except Exception:
            return False

    def close(self) -> None:
        if os.name == "nt" and self._handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self._handle)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._handle = None


def terminate_process_tree(proc: Optional[subprocess.Popen[str]]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=5,
                check=False,
            )
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                proc.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def compute_blended_tokens(usage: Optional[Dict[str, Any]], model: str = "deepseek-flash") -> Dict[str, Any]:
    """Normalize DSH (exclusive inputTokens) and OpenAI-style (inclusive) token counts."""
    if not isinstance(usage, dict):
        return {
            "uncached_input": 0,
            "cached_input": 0,
            "cache_write": 0,
            "output": 0,
            "total_input": 0,
            "context_tokens": 0,
            "blended_tokens": 0,
            "total_tokens": 0,
            "cache_hit_pct": 0.0,
            "est_cost_usd": 0.0,
        }

    raw_in = int(usage.get("inputTokens") or usage.get("input_tokens") or 0)
    cached = int(usage.get("cacheReadTokens") or usage.get("cached_input_tokens") or 0)
    cache_write = int(usage.get("cacheWriteTokens") or usage.get("cache_write_tokens") or 0)
    out = int(usage.get("outputTokens") or usage.get("output_tokens") or 0)
    total = int(usage.get("totalTokens") or usage.get("total_tokens") or 0)

    # DSH/pi-ai emits exclusive inputTokens (inputTokens + cacheReadTokens + cacheWriteTokens + outputTokens == totalTokens).
    # OpenAI-style emits inclusive input_tokens (input_tokens >= cached_input_tokens).
    is_dsh_exclusive = ("cacheReadTokens" in usage) or (
        total > 0 and cached > 0 and total >= raw_in + cached + out - 4
    )
    if is_dsh_exclusive:
        uncached_in = max(0, raw_in)
    else:
        uncached_in = max(0, raw_in - cached)

    total_input = uncached_in + cached + cache_write
    if total <= 0:
        total = total_input + out
    blended = uncached_in + cache_write + out
    hit_pct = round((cached / total_input) * 100.0, 1) if total_input > 0 else 0.0

    rates = MODEL_PRICING_PER_M.get(model, MODEL_PRICING_PER_M["deepseek-flash"])
    est_cost = (
        ((uncached_in + cache_write) * rates[0] + cached * rates[1] + out * rates[2]) / 1_000_000.0
    )
    return {
        "uncached_input": uncached_in,
        "cached_input": cached,
        "cache_write": cache_write,
        "output": out,
        "total_input": total_input,
        "context_tokens": total_input,
        "blended_tokens": blended,
        "total_tokens": total,
        "cache_hit_pct": hit_pct,
        "est_cost_usd": round(est_cost, 6),
    }


def resolve_antigravity_app_data_dir(cfg: Optional[Dict[str, Any]] = None) -> Path:
    raw = (
        str((cfg or {}).get("antigravity_app_data_dir") or "").strip()
        or os.environ.get("DSH_BRIDGE_AGY_APP_DATA_DIR", "").strip()
        or os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "").strip()
    )
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".gemini" / "antigravity"


def _find_transcript_file(app_data_dir: Path, conversation_id: Optional[str]) -> Tuple[Optional[str], Optional[Path]]:
    brain_dir = app_data_dir / "brain"
    if not brain_dir.is_dir():
        return conversation_id, None
    cid = (conversation_id or "").strip() or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if cid:
        cand = brain_dir / cid / ".system_generated" / "logs" / "transcript.jsonl"
        return cid, cand if cand.is_file() else None

    latest_path: Optional[Path] = None
    latest_mtime = -1.0
    latest_cid: Optional[str] = None
    for cand in brain_dir.glob("*/.system_generated/logs/transcript.jsonl"):
        try:
            st = cand.stat()
            if st.st_mtime > latest_mtime:
                latest_mtime = st.st_mtime
                latest_path = cand
                latest_cid = cand.parent.parent.parent.name
        except Exception:
            continue
    return latest_cid, latest_path


def read_antigravity_transcript_usage(
    app_data_dir: Path,
    *,
    conversation_id: Optional[str] = None,
    since: Optional[datetime.datetime] = None,
    until: Optional[datetime.datetime] = None,
) -> Dict[str, Any]:
    """Aggregate exact token telemetry from Antigravity's local transcript.jsonl."""
    resolved_cid, transcript_path = _find_transcript_file(app_data_dir, conversation_id)
    if transcript_path is None or not transcript_path.is_file():
        return {
            "found": False,
            "conversation_id": resolved_cid or "",
            "transcript_path": str(transcript_path) if transcript_path else "",
            "steps": 0,
            "uncached_input": 0,
            "cached_input": 0,
            "output": 0,
            "blended_tokens": 0,
            "total_tokens": 0,
            "cache_hit_pct": 0.0,
            "by_model": {},
        }

    steps = 0
    uncached = 0
    cached = 0
    output = 0
    by_model: Dict[str, Dict[str, int]] = {}
    first_ts: Optional[str] = None
    last_ts: Optional[str] = None

    for raw in transcript_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if not any(k in obj for k in ("input_tokens", "cache_read_tokens", "output_tokens")):
            continue

        dt = parse_iso(obj.get("created_at"))
        if since and (dt is None or dt < since):
            continue
        if until and (dt is None or dt > until):
            continue

        row_in = int(obj.get("input_tokens") or 0)
        row_cached = int(obj.get("cache_read_tokens") or 0)
        row_out = int(obj.get("output_tokens") or 0)
        model = str(obj.get("model") or "unknown")

        steps += 1
        uncached += row_in
        cached += row_cached
        output += row_out
        if first_ts is None and obj.get("created_at"):
            first_ts = str(obj.get("created_at"))
        if obj.get("created_at"):
            last_ts = str(obj.get("created_at"))

        m_bucket = by_model.setdefault(
            model,
            {"steps": 0, "uncached_input": 0, "cached_input": 0, "output": 0, "blended_tokens": 0, "total_tokens": 0},
        )
        m_bucket["steps"] += 1
        m_bucket["uncached_input"] += row_in
        m_bucket["cached_input"] += row_cached
        m_bucket["output"] += row_out
        m_bucket["blended_tokens"] += row_in + row_out
        m_bucket["total_tokens"] += row_in + row_cached + row_out

    total_in = uncached + cached
    hit_pct = round((cached / total_in) * 100.0, 1) if total_in > 0 else 0.0
    blended = uncached + output
    total_tokens = uncached + cached + output
    return {
        "found": True,
        "conversation_id": resolved_cid or "",
        "transcript_path": str(transcript_path),
        "steps": steps,
        "uncached_input": uncached,
        "cached_input": cached,
        "output": output,
        "blended_tokens": blended,
        "total_tokens": total_tokens,
        "cache_hit_pct": hit_pct,
        "first_step_at": first_ts,
        "last_step_at": last_ts,
        "by_model": by_model,
    }


def fetch_fleet_monitor_summary(fleet_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Query local 0-token NPU/GPU fleet monitor bypassing HTTP_PROXY."""
    if not fleet_cfg.get("enabled"):
        return {"enabled": False}
    base_url = str(fleet_cfg.get("url") or "http://127.0.0.1:8788").rstrip("/")
    url = base_url if base_url.endswith("/api/agent/servers") else f"{base_url}/api/agent/servers"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with opener.open(req, timeout=2.5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return {"enabled": True, "url": url, "ok": True, "data": payload}
    except Exception as exc:
        return {"enabled": True, "url": url, "ok": False, "error": str(exc)}


class UsageLedger:
    """Append-only JSONL ledger tracking 24h usage and warm reusable DSH sessions."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def append(self, entry: Dict[str, Any]) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_all(self) -> List[Dict[str, Any]]:
        with self._lock:
            if not self.path.is_file():
                return []
            rows: List[Dict[str, Any]] = []
            for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        rows.append(obj)
                except Exception:
                    continue
            return rows

    def recent_entries(self, hours: float = 24.0, now: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
        cutoff = (now or utc_now()) - datetime.timedelta(hours=hours)
        out: List[Dict[str, Any]] = []
        for row in self.read_all():
            dt = parse_iso(row.get("timestamp"))
            if dt and dt >= cutoff:
                out.append(row)
        return out

    def summarize_24h(self, now: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        entries = self.recent_entries(24.0, now=now)
        turns = [e for e in entries if e.get("kind") == "turn"]
        blended = sum(int(e.get("blended_tokens") or 0) for e in turns)
        cached = sum(int(e.get("cached_input") or 0) for e in turns)
        uncached = sum(int(e.get("uncached_input") or 0) for e in turns)
        output = sum(int(e.get("output") or 0) for e in turns)
        cost = round(sum(float(e.get("est_cost_usd") or 0.0) for e in turns), 6)
        heavy_turns = sum(1 for e in turns if int(e.get("blended_tokens") or 0) >= HEAVY_TURN_THRESHOLD)
        escalated_turns = sum(1 for e in turns if bool(e.get("escalated_effort")))
        total_in = uncached + cached
        hit_pct = round((cached / total_in) * 100.0, 1) if total_in > 0 else 0.0
        return {
            "turns_24h": len(turns),
            "blended_tokens_24h": blended,
            "uncached_input_24h": uncached,
            "cached_input_24h": cached,
            "output_24h": output,
            "est_cost_usd_24h": cost,
            "heavy_turns_24h": heavy_turns,
            "escalated_turns_24h": escalated_turns,
            "cache_hit_pct_24h": hit_pct,
        }

    def reusable_sessions(
        self,
        now: Optional[datetime.datetime] = None,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        ref_now = now or utc_now()
        by_sid: Dict[str, Dict[str, Any]] = {}
        for row in self.read_all():
            sid = str(row.get("session_id") or "").strip()
            if not sid:
                continue
            kind = row.get("kind")
            if kind == "session_closed":
                by_sid.pop(sid, None)
                continue
            if kind not in ("turn", "compact"):
                continue
            prev = by_sid.get(sid, {})
            merged = dict(prev)
            merged.update({k: v for k, v in row.items() if v is not None})
            if kind == "turn":
                merged["last_turn_at"] = row.get("timestamp")
            elif kind == "compact":
                merged["last_compact_at"] = row.get("timestamp")
            by_sid[sid] = merged

        results: List[Dict[str, Any]] = []
        for sid, info in by_sid.items():
            last_ts = parse_iso(info.get("last_turn_at") or info.get("timestamp"))
            if not last_ts:
                continue
            idle_min = round(max(0.0, (ref_now - last_ts).total_seconds() / 60.0), 1)
            ctx_tokens = int(info.get("last_context_tokens") or info.get("context_tokens") or 0)
            if idle_min <= KV_WARM_TTL_MINUTES:
                rec = "reuse_warm"
                if ctx_tokens >= HEAVY_CONTEXT_THRESHOLD:
                    rec = "reuse_warm_or_fresh_if_pivoting"
            elif idle_min <= KV_EXPIRED_MINUTES:
                rec = "reuse_borderline"
            else:
                rec = "kv_likely_expired_open_fresh"

            results.append(
                {
                    "session_id": sid,
                    "cwd": info.get("cwd", ""),
                    "role": info.get("role", "code"),
                    "model": info.get("model", ""),
                    "idle_minutes": idle_min,
                    "last_context_tokens": ctx_tokens,
                    "last_turn_at": info.get("last_turn_at") or info.get("timestamp"),
                    "compacted_at": info.get("last_compact_at"),
                    "recommendation": rec,
                }
            )

        results.sort(key=lambda x: x["idle_minutes"])
        return results[:limit]


class ActiveTurnState:
    """Thread-safe state container for an active or recently finished DSH turn."""

    def __init__(
        self,
        *,
        role: str,
        model: str,
        effort: str,
        sandbox: str,
        cwd: str,
        session_id: Optional[str],
        task_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        max_return_chars: int = 4000,
        full_output_dir: Optional[Path] = None,
        sanitize_outputs: bool = True,
        allow_heavy_turn: bool = False,
        escalated_effort: bool = False,
        fork_mode: Optional[str] = None,
        parent_session_id: Optional[str] = None,
    ) -> None:
        self.cond = threading.Condition()
        self.role = role
        self.model = model
        self.effort = effort
        self.sandbox = sandbox
        self.cwd = cwd
        self.session_id = session_id or f"pending-{uuid.uuid4().hex[:8]}"
        self.task_id = task_id or ""
        self.conversation_id = conversation_id or ""
        self.max_return_chars = max(0, int(max_return_chars))
        self.full_output_dir = full_output_dir
        self.full_output_path: Optional[Path] = None
        self.sanitize_outputs = sanitize_outputs
        self.allow_heavy_turn = allow_heavy_turn
        self.escalated_effort = escalated_effort
        self.fork_mode = fork_mode
        self.parent_session_id = parent_session_id

        self.status = "in_progress"
        self.guard_kind: Optional[str] = None
        self.guard_reason: Optional[str] = None
        self.error_message: Optional[str] = None
        self.final_text = ""
        self.text_chunks: List[str] = []
        self.recent_actions: List[str] = []

        self.model_steps = 0
        self.tool_calls = 0
        self.uncached_input = 0
        self.cached_input = 0
        self.cache_write = 0
        self.output = 0
        self.last_context_tokens = 0
        self.blended_tokens = 0
        self.est_cost_usd = 0.0

        self.started_at = utc_now()
        self.finished_at: Optional[datetime.datetime] = None
        self.wait_attempts = 0
        self.proc: Optional[subprocess.Popen[str]] = None
        self.patch_file: Optional[Path] = None
        self.ledger_recorded = False

    def next_adaptive_wait_seconds(self) -> float:
        idx = min(self.wait_attempts, len(ADAPTIVE_WAIT_SCHEDULE) - 1)
        self.wait_attempts += 1
        return ADAPTIVE_WAIT_SCHEDULE[idx]

    def record_action(self, summary: str) -> None:
        clean = (sanitize_text(summary) if self.sanitize_outputs else summary).strip()
        if not clean:
            return
        self.recent_actions.append(clean[:200])
        if len(self.recent_actions) > 15:
            self.recent_actions = self.recent_actions[-15:]

    def snapshot(self) -> Dict[str, Any]:
        total_in = self.uncached_input + self.cached_input + self.cache_write
        hit_pct = round((self.cached_input / total_in) * 100.0, 1) if total_in > 0 else 0.0
        elapsed = ((self.finished_at or utc_now()) - self.started_at).total_seconds()
        out: Dict[str, Any] = {
            "status": self.status,
            "session_id": self.session_id,
            "role": self.role,
            "model": self.model,
            "effort": self.effort,
            "sandbox": self.sandbox,
            "cwd": self.cwd,
            "elapsed_seconds": round(elapsed, 2),
            "model_steps": self.model_steps,
            "tool_calls": self.tool_calls,
            "usage": {
                "uncached_input": self.uncached_input,
                "cached_input": self.cached_input,
                "cache_write": self.cache_write,
                "output": self.output,
                "blended_tokens": self.blended_tokens,
                "last_context_tokens": self.last_context_tokens,
                "cache_hit_pct": hit_pct,
                "est_cost_usd": round(self.est_cost_usd, 6),
            },
            "recent_actions": list(self.recent_actions),
        }
        if self.task_id:
            out["task_id"] = self.task_id
        if self.conversation_id:
            out["conversation_id"] = self.conversation_id
        if self.fork_mode:
            out["fork_mode"] = self.fork_mode
        if self.parent_session_id:
            out["parent_session_id"] = self.parent_session_id
        if self.guard_kind:
            out["guard_kind"] = self.guard_kind
        if self.guard_reason:
            out["guard_reason"] = self.guard_reason
        if self.error_message:
            out["error"] = sanitize_text(self.error_message) if self.sanitize_outputs else self.error_message
        if self.status != "in_progress":
            raw_text = self.final_text or "".join(self.text_chunks)
            if self.sanitize_outputs:
                raw_text = sanitize_text(raw_text)
            if self.max_return_chars > 0 and len(raw_text) > self.max_return_chars:
                if self.full_output_path is None and self.full_output_dir is not None:
                    self.full_output_dir.mkdir(parents=True, exist_ok=True)
                    stamp = utc_now().strftime("%Y%m%dT%H%M%SZ")
                    safe_sid = re.sub(r"[^A-Za-z0-9_.-]+", "_", self.session_id)
                    out_file = self.full_output_dir / f"{safe_sid}_{stamp}.txt"
                    out_file.write_text(raw_text, encoding="utf-8")
                    self.full_output_path = out_file
                head_len = max(1, int(self.max_return_chars * 0.6))
                tail_len = max(1, int(self.max_return_chars * 0.3))
                omitted = max(0, len(raw_text) - head_len - tail_len)
                saved_note = f" full output saved to {self.full_output_path}" if self.full_output_path else ""
                out["final_text"] = (
                    f"{raw_text[:head_len]}\n\n"
                    f"... [truncated {omitted} chars to protect orchestrator context;{saved_note}] ...\n\n"
                    f"{raw_text[-tail_len:]}"
                )
                out["final_text_truncated"] = True
                out["final_text_total_chars"] = len(raw_text)
                if self.full_output_path is not None:
                    out["full_output_path"] = str(self.full_output_path)
            else:
                out["final_text"] = raw_text
        return out


class DSHBridge:
    """Manages DSH headless subprocesses, guardrails, session reuse, and warm compaction."""

    def __init__(
        self,
        config_path: Optional[Path] = None,
        ledger_path: Optional[Path] = None,
        start_watchdog: bool = True,
    ) -> None:
        self.cfg = load_bridge_config(config_path)
        self.dsh_home = resolve_dsh_home(self.cfg)
        self.antigravity_app_data_dir = resolve_antigravity_app_data_dir(self.cfg)
        self.ledger = UsageLedger(ledger_path or resolve_default_ledger_path())
        self.isolated_sessions_dir = resolve_isolated_sessions_dir(self.cfg, self.ledger.path)
        self.base_cmd = resolve_dsh_base_cmd()
        self._lock = threading.RLock()
        self._turns: Dict[str, ActiveTurnState] = {}
        self._job = WinJobObject()
        self._stop_event = threading.Event()
        self._compacted_markers: Dict[str, str] = {}
        self._watchdog_thread: Optional[threading.Thread] = None
        if start_watchdog and self.cfg["auto_compact"].get("enabled", True):
            self._start_watchdog()

    def _start_watchdog(self) -> None:
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            return
        t = threading.Thread(target=self._auto_compact_watchdog_loop, name="dsh-compact-watchdog", daemon=True)
        t.start()
        self._watchdog_thread = t

    def shutdown(self) -> None:
        self._stop_event.set()
        with self._lock:
            turns = list(self._turns.values())
        for turn in turns:
            if turn.proc and turn.proc.poll() is None:
                terminate_process_tree(turn.proc)
        self._job.close()

    def _effective_provider(self) -> str:
        prov = str(self.cfg.get("provider") or "auto").strip()
        if not prov or prov == "auto":
            return detect_default_provider(self.dsh_home)
        return prov

    def _build_dsh_command(
        self,
        *,
        prompt: str,
        model: str,
        sandbox: str,
        session_id: Optional[str] = None,
        add_dirs: Optional[List[str]] = None,
    ) -> Tuple[List[str], Dict[str, str], Path]:
        provider = self._effective_provider()
        sess_cfg = self.cfg.get("sessions") or {}
        sessions_root: Optional[Path] = None
        if sess_cfg.get("isolate", True):
            self.isolated_sessions_dir.mkdir(parents=True, exist_ok=True)
            sessions_root = self.isolated_sessions_dir

        patch_yaml = build_runtime_patch_yaml(
            provider=provider,
            model=model,
            disable_multi_agent=bool(self.cfg.get("disable_multi_agent", True)),
            sessions_root=sessions_root,
            custom_provider=self.cfg.get("custom_provider"),
        )
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".yml", prefix="dsh-bridge-patch-", delete=False, encoding="utf-8"
        ) as tf:
            tf.write(patch_yaml)
            patch_path = Path(tf.name)

        perm_mode, approval_policy = sandbox_to_dsh_flags(sandbox)
        launch_cmd, extra_env = resolve_dsh_launch(self.base_cmd)
        cmd = list(launch_cmd) + [
            "--profile",
            "headless",
            "--patch",
            str(patch_path),
        ]
        for extra_patch in self.cfg.get("extra_patches") or []:
            ep = Path(str(extra_patch)).expanduser()
            if ep.is_file():
                cmd.extend(["--patch", str(ep)])
        cmd.extend([
            "--json",
            "--permission-mode",
            perm_mode,
            "--approval-policy",
            approval_policy,
        ])
        if session_id:
            cmd.extend(["--session-id", session_id])
        for d in add_dirs or []:
            if d:
                cmd.extend(["--add-dir", d])
        # Pass task text via stdin ('-') so arbitrary multi-line prompts avoid Windows cmdline limits.
        cmd.append("-")

        env = os.environ.copy()
        env.update(extra_env)
        if str(self.cfg.get("dsh_home") or "").strip():
            env["DSH_HOME"] = str(self.dsh_home)
        return cmd, env, patch_path

    def check_preflight_guards(
        self,
        *,
        role: str,
        effort: str,
        allow_24h_overage: bool = False,
        allow_heavy_turn: bool = False,
        allow_escalated: bool = False,
    ) -> Optional[Dict[str, Any]]:
        limits = self.cfg["limits"]
        summary = self.ledger.summarize_24h()

        max_24h_tokens = int(limits.get("max_24h_blended_tokens") or 0)
        if max_24h_tokens > 0 and summary["blended_tokens_24h"] >= max_24h_tokens and not allow_24h_overage:
            return {
                "status": "blocked",
                "guard_kind": "hard_budget_stop",
                "guard_reason": (
                    f"24h blended token usage ({summary['blended_tokens_24h']:,}) reached ceiling "
                    f"({max_24h_tokens:,}). Pass allow_24h_overage=true only with explicit user approval."
                ),
                "usage_24h": summary,
            }

        max_24h_cost = float(limits.get("max_24h_cost_usd") or 0.0)
        if max_24h_cost > 0.0 and summary["est_cost_usd_24h"] >= max_24h_cost and not allow_24h_overage:
            return {
                "status": "blocked",
                "guard_kind": "hard_budget_stop",
                "guard_reason": (
                    f"24h estimated cost (${summary['est_cost_usd_24h']:.4f}) reached ceiling "
                    f"(${max_24h_cost:.4f}). Pass allow_24h_overage=true only with explicit user approval."
                ),
                "usage_24h": summary,
            }

        max_heavy = int(limits.get("max_heavy_turns_24h") or 0)
        if max_heavy > 0 and summary["heavy_turns_24h"] >= max_heavy and not allow_heavy_turn:
            return {
                "status": "blocked",
                "guard_kind": "hard_budget_stop",
                "guard_reason": (
                    f"24h heavy turns ({summary['heavy_turns_24h']}) reached limit ({max_heavy}). "
                    "Pass allow_heavy_turn=true only with explicit user approval."
                ),
                "usage_24h": summary,
            }

        is_escalated = role == "code" and effort in ("high", "xhigh", "max")
        max_esc = int(limits.get("max_escalated_24h") or 0)
        if is_escalated and max_esc > 0 and summary["escalated_turns_24h"] >= max_esc and not allow_escalated:
            return {
                "status": "blocked",
                "guard_kind": "hard_budget_stop",
                "guard_reason": (
                    f"24h escalated code turns ({summary['escalated_turns_24h']}) reached limit ({max_esc}). "
                    "Pass allow_escalated=true only with explicit user approval."
                ),
                "usage_24h": summary,
            }

        return None

    def _find_session_events_file(self, session_id: str) -> Optional[Path]:
        if not session_id:
            return None
        roots: List[Path] = []
        if (self.cfg.get("sessions") or {}).get("isolate", True):
            roots.append(self.isolated_sessions_dir)
        roots.append(self.dsh_home / "sessions")

        for sessions_root in roots:
            if not sessions_root.is_dir():
                continue
            direct = sessions_root / session_id / "events.jsonl"
            if direct.is_file():
                return direct
            for candidate in sessions_root.rglob("events.jsonl"):
                if candidate.parent.name == session_id:
                    return candidate
            for candidate in sessions_root.rglob(f"{session_id}*.jsonl"):
                if candidate.is_file():
                    return candidate
        return None

    def _delete_isolated_session_files(self, session_id: str) -> bool:
        """Delete persisted files for session_id ONLY if located inside isolated_sessions_dir."""
        if not session_id or not self.isolated_sessions_dir.is_dir():
            return False
        iso_root = self.isolated_sessions_dir.resolve()
        deleted = False

        def _is_within_iso(p: Path) -> bool:
            try:
                resolved = p.resolve()
                return resolved != iso_root and resolved.is_relative_to(iso_root)
            except Exception:
                return False

        for candidate in list(self.isolated_sessions_dir.rglob("events.jsonl")):
            if candidate.parent.name == session_id and _is_within_iso(candidate.parent):
                parent_slug = candidate.parent.parent
                shutil.rmtree(candidate.parent, ignore_errors=True)
                deleted = True
                if _is_within_iso(parent_slug) and not any(parent_slug.iterdir()):
                    try:
                        parent_slug.rmdir()
                    except Exception:
                        pass

        for candidate in list(self.isolated_sessions_dir.rglob(f"{session_id}*.jsonl")):
            if candidate.is_file() and _is_within_iso(candidate):
                try:
                    candidate.unlink()
                    deleted = True
                except Exception:
                    pass
        return deleted

    def prune_expired_isolated_sessions(self, now: Optional[datetime.datetime] = None) -> List[str]:
        """Remove idle non-active session artifacts in isolated_sessions_dir older than retention_days."""
        sess_cfg = self.cfg.get("sessions") or {}
        retention_days = int(sess_cfg.get("retention_days") or 0)
        if retention_days <= 0 or not self.isolated_sessions_dir.is_dir():
            return []

        cutoff_ts = (now or utc_now()).timestamp() - (retention_days * 86400.0)
        with self._lock:
            active_ids = {sid for sid, t in self._turns.items() if t.status == "in_progress"}

        pruned: List[str] = []
        iso_root = self.isolated_sessions_dir.resolve()
        for ev_file in list(self.isolated_sessions_dir.rglob("events.jsonl")):
            sess_dir = ev_file.parent
            sid = sess_dir.name
            if sid in active_ids:
                continue
            try:
                if ev_file.stat().st_mtime < cutoff_ts and sess_dir.resolve().is_relative_to(iso_root):
                    parent_slug = sess_dir.parent
                    shutil.rmtree(sess_dir, ignore_errors=True)
                    pruned.append(sid)
                    if parent_slug.resolve() != iso_root and not any(parent_slug.iterdir()):
                        try:
                            parent_slug.rmdir()
                        except Exception:
                            pass
            except Exception:
                continue
        return pruned

    def _clone_session_for_fork(self, parent_session_id: str) -> Optional[str]:
        src_file = self._find_session_events_file(parent_session_id)
        if not src_file:
            return None
        fork_id = f"session-{uuid.uuid4()}"
        if src_file.name == "events.jsonl":
            dst_dir = src_file.parent.parent / fork_id
            dst_dir.mkdir(parents=True, exist_ok=True)
            dst_file = dst_dir / "events.jsonl"
        else:
            dst_file = src_file.parent / f"{fork_id}.jsonl"

        rewritten_lines: List[str] = []
        for raw in src_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict) and obj.get("sessionId") == parent_session_id:
                    obj["sessionId"] = fork_id
                rewritten_lines.append(json.dumps(obj, ensure_ascii=False))
            except Exception:
                rewritten_lines.append(raw)
        dst_file.write_text("\n".join(rewritten_lines) + ("\n" if rewritten_lines else ""), encoding="utf-8")
        return fork_id

    def _evaluate_mid_turn_guards_locked(self, turn: ActiveTurnState) -> Optional[Tuple[str, str]]:
        limits = self.cfg["limits"]
        max_turn = int(limits.get("max_turn_blended_tokens") or 0)
        if max_turn > 0 and turn.blended_tokens >= max_turn and not turn.allow_heavy_turn:
            return (
                "hard_budget_stop",
                f"Turn blended tokens ({turn.blended_tokens:,}) reached per-turn ceiling ({max_turn:,}).",
            )

        max_steps = int(limits.get("max_model_steps_by_role", {}).get(turn.role, 200))
        if max_steps > 0 and turn.model_steps >= max_steps:
            return (
                "step_checkpoint",
                f"Reached step checkpoint ({turn.model_steps}/{max_steps} steps) for role={turn.role}.",
            )

        max_tools = int(limits.get("max_tool_calls_by_role", {}).get(turn.role, 300))
        if max_tools > 0 and turn.tool_calls >= max_tools:
            return (
                "step_checkpoint",
                f"Reached tool-call checkpoint ({turn.tool_calls}/{max_tools} calls) for role={turn.role}.",
            )
        return None

    def _record_turn_ledger_locked(self, turn: ActiveTurnState) -> None:
        if turn.ledger_recorded or turn.session_id.startswith("pending-"):
            return
        turn.ledger_recorded = True
        self.ledger.append(
            {
                "kind": "turn",
                "timestamp": utc_iso(turn.finished_at or utc_now()),
                "started_at": utc_iso(turn.started_at),
                "finished_at": utc_iso(turn.finished_at or utc_now()),
                "session_id": turn.session_id,
                "task_id": turn.task_id or None,
                "conversation_id": turn.conversation_id or None,
                "cwd": turn.cwd,
                "role": turn.role,
                "model": turn.model,
                "effort": turn.effort,
                "status": turn.status,
                "model_steps": turn.model_steps,
                "tool_calls": turn.tool_calls,
                "uncached_input": turn.uncached_input,
                "cached_input": turn.cached_input,
                "cache_write": turn.cache_write,
                "output": turn.output,
                "blended_tokens": turn.blended_tokens,
                "last_context_tokens": turn.last_context_tokens,
                "est_cost_usd": round(turn.est_cost_usd, 6),
                "escalated_effort": turn.escalated_effort,
            }
        )

    def _handle_ndjson_event(self, turn: ActiveTurnState, ev: Dict[str, Any]) -> None:
        ev_type = str(ev.get("type") or "")
        should_kill = False
        with turn.cond:
            if ev_type == "session":
                sid = str(ev.get("sessionId") or "").strip()
                if sid and sid != turn.session_id:
                    old_sid = turn.session_id
                    turn.session_id = sid
                    with self._lock:
                        if old_sid in self._turns:
                            self._turns.pop(old_sid, None)
                        self._turns[sid] = turn
            elif ev_type == "status":
                phase = str(ev.get("phase") or "")
                if phase == "step_start":
                    turn.model_steps += 1
                elif phase == "step_end":
                    usage = ev.get("usage")
                    if isinstance(usage, dict):
                        norm = compute_blended_tokens(usage, model=turn.model)
                        turn.uncached_input += norm["uncached_input"]
                        turn.cached_input += norm["cached_input"]
                        turn.cache_write += norm["cache_write"]
                        turn.output += norm["output"]
                        turn.blended_tokens += norm["blended_tokens"]
                        turn.est_cost_usd += norm["est_cost_usd"]
                        if norm["context_tokens"] > 0:
                            turn.last_context_tokens = norm["context_tokens"]
                elif phase == "turn_end":
                    reason = ev.get("reason") or {}
                    if isinstance(reason, dict) and reason.get("kind") == "error":
                        err = reason.get("error") or {}
                        turn.error_message = str(err.get("message") or err or "turn failed")
            elif ev_type in ("text", "delta"):
                txt = ev.get("text")
                if isinstance(txt, str) and txt:
                    turn.text_chunks.append(txt)
            elif ev_type in ("tool_call", "tool_use", "tool_start", "tool_execution_start"):
                turn.tool_calls += 1
                tname = ev.get("toolName") or ev.get("name") or ev.get("tool") or "tool"
                turn.record_action(f"tool:{tname}")
            elif ev_type == "final":
                sid = str(ev.get("sessionId") or "").strip()
                if sid and sid != turn.session_id:
                    old_sid = turn.session_id
                    turn.session_id = sid
                    with self._lock:
                        if old_sid in self._turns:
                            self._turns.pop(old_sid, None)
                        self._turns[sid] = turn
                if isinstance(ev.get("text"), str):
                    turn.final_text = ev["text"]
                reason = ev.get("reason") or {}
                if isinstance(reason, dict) and reason.get("kind") == "error":
                    err = reason.get("error") or {}
                    turn.error_message = str(err.get("message") or err or "DSH error")
                    turn._final_failed = True  # type: ignore[attr-defined]
                return

            guard = self._evaluate_mid_turn_guards_locked(turn)
            if guard and turn.status == "in_progress":
                turn.guard_kind, turn.guard_reason = guard
                turn.status = "paused_by_guard"
                turn.finished_at = utc_now()
                self._record_turn_ledger_locked(turn)
                should_kill = True
                turn.cond.notify_all()

        if should_kill:
            terminate_process_tree(turn.proc)

    def _run_turn_process(self, turn: ActiveTurnState, cmd: List[str], env: Dict[str, str], prompt: str) -> None:
        stderr_lines: List[str] = []
        popen_kwargs: Dict[str, Any] = {
            "cwd": turn.cwd,
            "env": env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = subprocess.Popen(cmd, **popen_kwargs)
            turn.proc = proc
            self._job.assign(proc)
        except Exception as exc:
            with turn.cond:
                turn.status = "failed"
                turn.error_message = f"Failed to launch dsh process: {exc}"
                turn.finished_at = utc_now()
                turn.cond.notify_all()
            if turn.patch_file:
                turn.patch_file.unlink(missing_ok=True)
            return

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                clean = line.rstrip("\r\n")
                if clean:
                    stderr_lines.append(clean)
                    if len(stderr_lines) > 50:
                        stderr_lines.pop(0)

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()

        try:
            if proc.stdin is not None:
                proc.stdin.write(prompt)
                proc.stdin.close()
        except Exception:
            pass

        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("{"):
                    try:
                        ev = json.loads(line)
                        if isinstance(ev, dict):
                            self._handle_ndjson_event(turn, ev)
                            continue
                    except Exception:
                        pass
                with turn.cond:
                    turn.record_action(line)
        finally:
            rc = proc.wait()
            err_thread.join(timeout=2.0)
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            if turn.patch_file:
                turn.patch_file.unlink(missing_ok=True)
            if (
                turn.fork_mode == "physical_clone"
                and bool((self.cfg.get("sessions") or {}).get("auto_cleanup_fork_review", True))
                and not turn.session_id.startswith("pending-")
            ):
                self._delete_isolated_session_files(turn.session_id)
            with turn.cond:
                if turn.status == "in_progress":
                    if getattr(turn, "_final_failed", False) or rc != 0:
                        turn.status = "failed"
                        if not turn.error_message:
                            tail = "\n".join(stderr_lines[-5:]) if stderr_lines else f"exit code {rc}"
                            turn.error_message = f"dsh exited with {rc}: {tail}"
                    else:
                        turn.status = "completed"
                    turn.finished_at = utc_now()
                    self._record_turn_ledger_locked(turn)
                turn.cond.notify_all()

    def _launch_turn(
        self,
        *,
        prompt: str,
        cwd: str,
        role: str,
        model: str,
        effort: str,
        sandbox: str,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        add_dirs: Optional[List[str]] = None,
        allow_24h_overage: bool = False,
        allow_heavy_turn: bool = False,
        allow_escalated: bool = False,
        fork_mode: Optional[str] = None,
        parent_session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        blocked = self.check_preflight_guards(
            role=role,
            effort=effort,
            allow_24h_overage=allow_24h_overage,
            allow_heavy_turn=allow_heavy_turn,
            allow_escalated=allow_escalated,
        )
        if blocked:
            return blocked

        resolved_cwd = str(Path(cwd).expanduser().resolve())
        if not Path(resolved_cwd).is_dir():
            return {"status": "failed", "error": f"Working directory does not exist: {resolved_cwd}"}

        out_cfg = self.cfg.get("output", {})
        max_return_chars = int(out_cfg.get("max_return_chars") or 0)
        raw_out_dir = str(out_cfg.get("full_output_dir") or "").strip()
        full_output_dir = Path(raw_out_dir).expanduser() if raw_out_dir else (self.ledger.path.parent / "dsh_outputs")

        effective_cid = (conversation_id or "").strip() or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip() or None

        cmd, env, patch_path = self._build_dsh_command(
            prompt=prompt,
            model=model,
            sandbox=sandbox,
            session_id=session_id,
            add_dirs=add_dirs,
        )
        turn = ActiveTurnState(
            role=role,
            model=model,
            effort=effort,
            sandbox=sandbox,
            cwd=resolved_cwd,
            session_id=session_id,
            task_id=task_id,
            conversation_id=effective_cid,
            max_return_chars=max_return_chars,
            full_output_dir=full_output_dir,
            sanitize_outputs=bool((self.cfg.get("security") or {}).get("sanitize_outputs", True)),
            allow_heavy_turn=allow_heavy_turn,
            escalated_effort=(role == "code" and effort in ("high", "xhigh", "max")),
            fork_mode=fork_mode,
            parent_session_id=parent_session_id,
        )
        turn.patch_file = patch_path

        with self._lock:
            self._turns[turn.session_id] = turn

        worker = threading.Thread(
            target=self._run_turn_process,
            args=(turn, cmd, env, prompt),
            name=f"dsh-turn-{turn.session_id[:12]}",
            daemon=True,
        )
        worker.start()

        # Brief initial wait (up to 15s) to catch fast replies or immediate auth/launch errors.
        return self.wait_for_turn(turn.session_id, wait_seconds=15.0, _count_attempt=False)

    def wait_for_turn(
        self,
        session_id: str,
        wait_seconds: Optional[float] = None,
        _count_attempt: bool = True,
    ) -> Dict[str, Any]:
        with self._lock:
            turn = self._turns.get(session_id)
        if turn is None:
            return {"status": "not_found", "error": f"Unknown session_id: {session_id}"}

        with turn.cond:
            timeout = (
                float(wait_seconds)
                if wait_seconds is not None
                else (turn.next_adaptive_wait_seconds() if _count_attempt else 15.0)
            )
            if turn.status == "in_progress":
                turn.cond.wait(timeout=max(0.1, timeout))
            snap = turn.snapshot()
            snap["wait_window_seconds"] = timeout
            return snap

    def _compact_session_internal(self, session_id: str, cwd: str, model: str) -> bool:
        if not Path(cwd).is_dir():
            return False
        cmd, env, patch_path = self._build_dsh_command(
            prompt="/compact",
            model=model,
            sandbox="read-only",
            session_id=session_id,
        )
        try:
            proc = subprocess.run(
                cmd,
                cwd=cwd,
                env=env,
                input="/compact",
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
            ok = proc.returncode == 0
            if ok:
                self.ledger.append(
                    {
                        "kind": "compact",
                        "timestamp": utc_iso(),
                        "session_id": session_id,
                        "cwd": cwd,
                        "model": model,
                    }
                )
            return ok
        except Exception as exc:
            log_err(f"Auto-compact failed for {session_id}: {exc}")
            return False
        finally:
            patch_path.unlink(missing_ok=True)

    def run_auto_compact_sweep(self, now: Optional[datetime.datetime] = None) -> List[Dict[str, Any]]:
        ac_cfg = self.cfg.get("auto_compact", {})
        if not ac_cfg.get("enabled", True):
            return []
        min_idle = float(ac_cfg.get("idle_minutes", 40.0))
        max_idle = float(ac_cfg.get("max_idle_minutes", 52.0))
        min_ctx = int(ac_cfg.get("min_context_tokens", 200_000))

        actions: List[Dict[str, Any]] = []
        ref_now = now or utc_now()
        for sess in self.ledger.reusable_sessions(now=ref_now, limit=50):
            sid = sess["session_id"]
            idle = float(sess["idle_minutes"])
            ctx = int(sess["last_context_tokens"])
            if ctx < min_ctx:
                continue
            if not (min_idle <= idle <= max_idle):
                continue
            last_turn_at = sess.get("last_turn_at")
            compacted_at = sess.get("compacted_at")
            last_turn_dt = parse_iso(last_turn_at)
            compacted_dt = parse_iso(compacted_at)
            if compacted_dt and last_turn_dt and compacted_dt >= last_turn_dt:
                continue
            with self._lock:
                active = self._turns.get(sid)
                if active and active.status == "in_progress":
                    continue
                marker = f"{last_turn_at or 'none'}:{ctx}"
                if self._compacted_markers.get(sid) == marker:
                    continue
                self._compacted_markers[sid] = marker

            ok = self._compact_session_internal(
                session_id=sid,
                cwd=sess.get("cwd") or str(REPO_ROOT),
                model=sess.get("model") or self.cfg["roles"]["code"]["model"],
            )
            actions.append({"session_id": sid, "idle_minutes": idle, "context_tokens": ctx, "ok": ok})
        return actions

    def _auto_compact_watchdog_loop(self) -> None:
        poll = max(5.0, float(self.cfg["auto_compact"].get("poll_seconds", 60.0)))
        while not self._stop_event.wait(timeout=poll):
            try:
                self.run_auto_compact_sweep()
                self.prune_expired_isolated_sessions()
            except Exception as exc:
                log_err(f"Watchdog sweep error: {exc}")

    def run_doctor(self) -> Dict[str, Any]:
        """Run 0-token health diagnostics across DSH CLI, auth, session isolation, and telemetry."""
        checks: List[Dict[str, Any]] = []
        warnings: List[str] = []

        launch_cmd, _ = resolve_dsh_launch(self.base_cmd)
        first = launch_cmd[0] if launch_cmd else ""
        cmd_ok = bool(first) and (Path(first).is_file() or shutil.which(first) is not None)
        checks.append({"name": "dsh_cli", "ok": cmd_ok, "detail": launch_cmd})
        if not cmd_ok:
            warnings.append(f"DSH executable not found: {first}")

        provider = self._effective_provider()
        checks.append({"name": "provider", "ok": bool(provider), "detail": provider})

        sess_cfg = self.cfg.get("sessions") or {}
        iso_enabled = bool(sess_cfg.get("isolate", True))
        iso_ok = True
        if iso_enabled:
            try:
                self.isolated_sessions_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                iso_ok = False
                warnings.append(f"Cannot create isolated_sessions_dir: {exc}")
        checks.append({"name": "isolated_sessions", "ok": iso_ok, "detail": str(self.isolated_sessions_dir) if iso_enabled else "disabled"})

        agy_ok = self.antigravity_app_data_dir.is_dir()
        checks.append({"name": "antigravity_telemetry_dir", "ok": agy_ok, "detail": str(self.antigravity_app_data_dir)})
        if not agy_ok:
            warnings.append(f"Antigravity app_data_dir not found at {self.antigravity_app_data_dir}")

        for ep in self.cfg.get("extra_patches") or []:
            p = Path(str(ep)).expanduser()
            ok = p.is_file()
            checks.append({"name": f"extra_patch:{p.name}", "ok": ok, "detail": str(p)})
            if not ok:
                warnings.append(f"Configured extra_patch missing: {p}")

        overall_ok = all(c["ok"] for c in checks if c["name"] in ("dsh_cli", "provider", "isolated_sessions"))
        return {"ok": overall_ok, "checks": checks, "warnings": warnings}

    # ---------------- MCP Tool Handlers ----------------

    def tool_status(self) -> Dict[str, Any]:
        now = utc_now()
        with self._lock:
            active_turns = [t.snapshot() for t in self._turns.values() if t.status == "in_progress"]
        return {
            "provider": self._effective_provider(),
            "dsh_cmd": self.base_cmd,
            "dsh_home": str(self.dsh_home),
            "isolated_sessions_dir": str(self.isolated_sessions_dir),
            "config": self.cfg,
            "doctor": self.run_doctor(),
            "usage_24h": self.ledger.summarize_24h(now=now),
            "active_turns": active_turns,
            "reusable_sessions": self.ledger.reusable_sessions(now=now),
            "fleet_monitor": fetch_fleet_monitor_summary(self.cfg.get("fleet_monitor", {})),
        }

    def tool_start(self, args: Dict[str, Any]) -> Dict[str, Any]:
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            return {"status": "failed", "error": "prompt is required"}
        role = str(args.get("role") or "code").strip().lower()
        if role not in ("explore", "code", "write", "review", "brainstorm"):
            return {"status": "failed", "error": f"Invalid role: {role}"}

        role_cfg = self.cfg["roles"][role]
        model = str(args.get("model") or role_cfg["model"]).strip()
        effort = str(args.get("effort") or role_cfg["effort"]).strip()
        sandbox = str(args.get("sandbox") or role_cfg["sandbox"]).strip()
        cwd = str(args.get("cwd") or os.getcwd()).strip()
        session_id = str(args.get("session_id") or "").strip() or None
        task_id = str(args.get("task_id") or "").strip() or None
        conversation_id = str(args.get("conversation_id") or "").strip() or None
        add_dirs = [str(d) for d in (args.get("add_dirs") or []) if d]

        return self._launch_turn(
            prompt=prompt,
            cwd=cwd,
            role=role,
            model=model,
            effort=effort,
            sandbox=sandbox,
            session_id=session_id,
            task_id=task_id,
            conversation_id=conversation_id,
            add_dirs=add_dirs,
            allow_24h_overage=bool(args.get("allow_24h_overage", False)),
            allow_heavy_turn=bool(args.get("allow_heavy_turn", False)),
            allow_escalated=bool(args.get("allow_escalated", False)),
        )

    def tool_wait(self, args: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return {"status": "failed", "error": "session_id is required"}
        raw_wait = args.get("wait_seconds")
        wait_sec = float(raw_wait) if raw_wait is not None else None
        return self.wait_for_turn(sid, wait_seconds=wait_sec)

    def tool_steer(self, args: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(args.get("session_id") or "").strip()
        instruction = str(args.get("instruction") or "").strip()
        if not sid or not instruction:
            return {"status": "failed", "error": "session_id and instruction are required"}

        with self._lock:
            prev = self._turns.get(sid)
        if prev is not None and prev.status == "in_progress":
            with prev.cond:
                prev.guard_kind = "steered"
                prev.guard_reason = "Interrupted for mid-turn steering"
                prev.status = "interrupted"
                prev.finished_at = utc_now()
                self._record_turn_ledger_locked(prev)
                prev.cond.notify_all()
            terminate_process_tree(prev.proc)
            time.sleep(0.25)

        cwd = str(args.get("cwd") or (prev.cwd if prev else os.getcwd()))
        role = prev.role if prev else "code"
        role_cfg = self.cfg["roles"][role]
        task_id = str(args.get("task_id") or (prev.task_id if prev else "")).strip() or None
        conversation_id = str(args.get("conversation_id") or (prev.conversation_id if prev else "")).strip() or None
        steer_prompt = f"[MID-TURN STEERING FROM ORCHESTRATOR]\n{instruction}"
        return self._launch_turn(
            prompt=steer_prompt,
            cwd=cwd,
            role=role,
            model=prev.model if prev else role_cfg["model"],
            effort=prev.effort if prev else role_cfg["effort"],
            sandbox=prev.sandbox if prev else role_cfg["sandbox"],
            session_id=sid,
            task_id=task_id,
            conversation_id=conversation_id,
            allow_24h_overage=bool(args.get("allow_24h_overage", False)),
            allow_heavy_turn=bool(args.get("allow_heavy_turn", False)),
            allow_escalated=bool(args.get("allow_escalated", False)),
        )

    def tool_fork_review(self, args: Dict[str, Any]) -> Dict[str, Any]:
        parent_sid = str(args.get("session_id") or "").strip()
        prompt = str(args.get("prompt") or "Audit the recent changes strictly in read-only mode for correctness, edge cases, and regressions.").strip()
        if not parent_sid:
            return {"status": "failed", "error": "session_id is required"}

        with self._lock:
            parent_turn = self._turns.get(parent_sid)
        cwd = str(args.get("cwd") or (parent_turn.cwd if parent_turn else os.getcwd()))
        task_id = str(args.get("task_id") or (parent_turn.task_id if parent_turn else "")).strip() or None
        conversation_id = str(args.get("conversation_id") or (parent_turn.conversation_id if parent_turn else "")).strip() or None
        review_cfg = self.cfg["roles"]["review"]
        model = str(args.get("model") or review_cfg["model"]).strip()
        effort = str(args.get("effort") or review_cfg["effort"]).strip()

        forked_sid = self._clone_session_for_fork(parent_sid)
        if forked_sid:
            return self._launch_turn(
                prompt=prompt,
                cwd=cwd,
                role="review",
                model=model,
                effort=effort,
                sandbox="read-only",
                session_id=forked_sid,
                task_id=task_id,
                conversation_id=conversation_id,
                fork_mode="physical_clone",
                parent_session_id=parent_sid,
                allow_24h_overage=bool(args.get("allow_24h_overage", False)),
                allow_heavy_turn=bool(args.get("allow_heavy_turn", False)),
            )

        handoff = (
            f"[FORKED READ-ONLY REVIEW OF SESSION {parent_sid}]\n"
            f"Note: Parent session transcript file was unavailable for physical clone; inspect the repo directly in read-only mode.\n\n"
            f"Review task:\n{prompt}"
        )
        return self._launch_turn(
            prompt=handoff,
            cwd=cwd,
            role="review",
            model=model,
            effort=effort,
            sandbox="read-only",
            session_id=None,
            task_id=task_id,
            conversation_id=conversation_id,
            fork_mode="summary_fallback",
            parent_session_id=parent_sid,
            allow_24h_overage=bool(args.get("allow_24h_overage", False)),
            allow_heavy_turn=bool(args.get("allow_heavy_turn", False)),
        )

    def tool_interrupt(self, args: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return {"status": "failed", "error": "session_id is required"}
        with self._lock:
            turn = self._turns.get(sid)
        if turn is None:
            return {"status": "not_found", "session_id": sid}
        with turn.cond:
            if turn.status == "in_progress":
                turn.status = "interrupted"
                turn.guard_kind = "interrupted"
                turn.guard_reason = "Interrupted by orchestrator"
                turn.finished_at = utc_now()
                self._record_turn_ledger_locked(turn)
                turn.cond.notify_all()
        terminate_process_tree(turn.proc)
        return turn.snapshot()

    def tool_close(self, args: Dict[str, Any]) -> Dict[str, Any]:
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return {"status": "failed", "error": "session_id is required"}
        with self._lock:
            turn = self._turns.pop(sid, None)
        if turn and turn.status == "in_progress":
            terminate_process_tree(turn.proc)
        default_del = bool((self.cfg.get("sessions") or {}).get("delete_on_close", True))
        delete_files = bool(args.get("delete_files", default_del))
        files_deleted = self._delete_isolated_session_files(sid) if delete_files else False
        self.ledger.append({"kind": "session_closed", "timestamp": utc_iso(), "session_id": sid})
        return {"status": "closed", "session_id": sid, "files_deleted": files_deleted}

    def tool_task_report(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Compare Antigravity vs DSH real token usage for a task or conversation (0 LLM cost)."""
        task_id = str(args.get("task_id") or "").strip() or None
        conversation_id = str(args.get("conversation_id") or "").strip() or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip() or None
        scope = str(args.get("scope") or "auto").strip().lower()
        since_dt = parse_iso(args.get("since"))
        until_dt = parse_iso(args.get("until"))

        all_turns = [e for e in self.ledger.read_all() if e.get("kind") == "turn"]
        if task_id:
            dsh_turns = [
                e for e in all_turns
                if e.get("task_id") == task_id and (not conversation_id or not e.get("conversation_id") or e.get("conversation_id") == conversation_id)
            ]
        elif conversation_id:
            dsh_turns = [e for e in all_turns if e.get("conversation_id") == conversation_id]
        else:
            dsh_turns = [e for e in self.ledger.recent_entries(24.0) if e.get("kind") == "turn"]

        if not conversation_id:
            for e in reversed(dsh_turns):
                if e.get("conversation_id"):
                    conversation_id = str(e["conversation_id"])
                    break

        dsh_uncached = sum(int(e.get("uncached_input") or 0) for e in dsh_turns)
        dsh_cached = sum(int(e.get("cached_input") or 0) for e in dsh_turns)
        dsh_cache_write = sum(int(e.get("cache_write") or 0) for e in dsh_turns)
        dsh_output = sum(int(e.get("output") or 0) for e in dsh_turns)
        dsh_blended = sum(int(e.get("blended_tokens") or 0) for e in dsh_turns)
        dsh_total = dsh_uncached + dsh_cached + dsh_cache_write + dsh_output
        dsh_cost = round(sum(float(e.get("est_cost_usd") or 0.0) for e in dsh_turns), 6)
        dsh_in_total = dsh_uncached + dsh_cached + dsh_cache_write
        dsh_hit = round((dsh_cached / dsh_in_total) * 100.0, 1) if dsh_in_total > 0 else 0.0

        by_role: Dict[str, Dict[str, int]] = {}
        by_model: Dict[str, Dict[str, int]] = {}
        start_times: List[datetime.datetime] = []
        end_times: List[datetime.datetime] = []
        for e in dsh_turns:
            st = parse_iso(e.get("started_at") or e.get("timestamp"))
            et = parse_iso(e.get("finished_at") or e.get("timestamp"))
            if st:
                start_times.append(st)
            if et:
                end_times.append(et)
            for key, bucket in ((str(e.get("role") or "code"), by_role), (str(e.get("model") or "unknown"), by_model)):
                b = bucket.setdefault(key, {"turns": 0, "blended_tokens": 0, "cached_input": 0, "output": 0})
                b["turns"] += 1
                b["blended_tokens"] += int(e.get("blended_tokens") or 0)
                b["cached_input"] += int(e.get("cached_input") or 0)
                b["output"] += int(e.get("output") or 0)

        effective_scope = scope
        if effective_scope == "auto":
            if since_dt or until_dt:
                effective_scope = "task_window"
            elif task_id and start_times and conversation_id:
                other_tasks = {
                    e.get("task_id")
                    for e in all_turns
                    if e.get("conversation_id") == conversation_id and e.get("task_id") and e.get("task_id") != task_id
                }
                effective_scope = "task_window" if other_tasks else "conversation"
            else:
                effective_scope = "conversation"

        win_since = since_dt
        win_until = until_dt
        if effective_scope == "task_window" and start_times and end_times:
            if win_since is None:
                win_since = min(start_times) - datetime.timedelta(seconds=120)
            if win_until is None:
                win_until = max(end_times) + datetime.timedelta(seconds=60)

        agy = read_antigravity_transcript_usage(
            self.antigravity_app_data_dir,
            conversation_id=conversation_id,
            since=win_since,
            until=win_until,
        )

        agy_blended = int(agy["blended_tokens"])
        agy_total = int(agy["total_tokens"])
        sum_blended = agy_blended + dsh_blended
        sum_total = agy_total + dsh_total
        comparison = {
            "scope_used": effective_scope,
            "window_since": utc_iso(win_since) if win_since else None,
            "window_until": utc_iso(win_until) if win_until else None,
            "blended_ratio_agy_to_dsh": f"1 : {round(dsh_blended / agy_blended, 2)}" if agy_blended > 0 and dsh_blended > 0 else ("N/A" if dsh_blended == 0 else "0 : 1"),
            "total_ratio_agy_to_dsh": f"1 : {round(dsh_total / agy_total, 2)}" if agy_total > 0 and dsh_total > 0 else ("N/A" if dsh_total == 0 else "0 : 1"),
            "dsh_share_blended_pct": round((dsh_blended / sum_blended) * 100.0, 1) if sum_blended > 0 else 0.0,
            "dsh_share_total_pct": round((dsh_total / sum_total) * 100.0, 1) if sum_total > 0 else 0.0,
        }

        return {
            "task_id": task_id,
            "conversation_id": agy.get("conversation_id") or conversation_id or "",
            "dsh": {
                "turns": len(dsh_turns),
                "uncached_input": dsh_uncached,
                "cached_input": dsh_cached,
                "cache_write": dsh_cache_write,
                "output": dsh_output,
                "blended_tokens": dsh_blended,
                "total_tokens": dsh_total,
                "cache_hit_pct": dsh_hit,
                "est_cost_usd": dsh_cost,
                "by_role": by_role,
                "by_model": by_model,
            },
            "antigravity": agy,
            "comparison": comparison,
        }


TOOL_SCHEMAS: List[Dict[str, Any]] = [
    {
        "name": "dsh_status",
        "description": "0-token check of DSH Bridge config, 24h token/cost usage, active turns, warm reusable sessions (50m KV TTL), and optional fleet_monitor status.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "dsh_start",
        "description": "Start or resume a warm persistent DSH headless session with budget guardrails and --patch isolation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Task instruction for DSH."},
                "cwd": {"type": "string", "description": "Absolute working directory path."},
                "role": {"type": "string", "enum": ["explore", "code", "write", "review", "brainstorm"], "default": "code"},
                "session_id": {"type": "string", "description": "Existing DSH session_id to resume warmly."},
                "task_id": {"type": "string", "description": "Optional task identifier for dual-side token reporting."},
                "conversation_id": {"type": "string", "description": "Optional Antigravity conversation ID for token reporting."},
                "model": {"type": "string", "description": "Optional model override."},
                "effort": {"type": "string", "description": "Optional effort override."},
                "sandbox": {"type": "string", "enum": ["read-only", "workspace-write", "danger-full-access"]},
                "add_dirs": {"type": "array", "items": {"type": "string"}},
                "allow_24h_overage": {"type": "boolean", "default": False},
                "allow_heavy_turn": {"type": "boolean", "default": False},
                "allow_escalated": {"type": "boolean", "default": False},
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "dsh_wait",
        "description": "0-token wait on an active DSH session. Omit wait_seconds for adaptive backoff (120->180->240->300s) with instant wakeup.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "wait_seconds": {"type": "number", "description": "Optional explicit timeout in seconds."},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "dsh_steer",
        "description": "Interrupt (if running) and steer an existing DSH session with updated instructions without losing session context.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "instruction": {"type": "string"},
                "cwd": {"type": "string"},
                "task_id": {"type": "string"},
                "conversation_id": {"type": "string"},
            },
            "required": ["session_id", "instruction"],
        },
    },
    {
        "name": "dsh_fork_review",
        "description": "Fork an existing DSH session into a strictly read-only review session without polluting the parent session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Parent coding session_id to fork."},
                "prompt": {"type": "string", "description": "Audit prompt."},
                "cwd": {"type": "string"},
                "task_id": {"type": "string"},
                "conversation_id": {"type": "string"},
                "model": {"type": "string"},
                "effort": {"type": "string"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "dsh_interrupt",
        "description": "0-token idempotent interrupt of an active DSH turn while preserving its persisted session_id.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
    },
    {
        "name": "dsh_close",
        "description": "0-token release/close of a DSH session from active bridge tracking, reusable pool, and (when isolated) disk.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "delete_files": {"type": "boolean", "description": "Delete isolated session files on disk (defaults to config sessions.delete_on_close)."},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "dsh_task_report",
        "description": "0-LLM-cost dual-side token usage comparison (Antigravity transcript.jsonl vs DSH ledger) for a task or conversation.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task identifier passed to dsh_start."},
                "conversation_id": {"type": "string", "description": "Antigravity conversation ID (defaults to active conversation)."},
                "scope": {"type": "string", "enum": ["auto", "task_window", "conversation"], "default": "auto"},
                "since": {"type": "string", "description": "Optional ISO-8601 start timestamp filter."},
                "until": {"type": "string", "description": "Optional ISO-8601 end timestamp filter."},
            },
        },
    },
]


class MCPStdioServer:
    """Minimal JSON-RPC 2.0 MCP server over stdin/stdout."""

    def __init__(self, bridge: DSHBridge) -> None:
        self.bridge = bridge
        self._write_lock = threading.Lock()

    def _write_json(self, obj: Dict[str, Any]) -> None:
        line = json.dumps(obj, ensure_ascii=False)
        with self._write_lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def _dispatch_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        handlers = {
            "dsh_status": lambda a: self.bridge.tool_status(),
            "dsh_start": self.bridge.tool_start,
            "dsh_wait": self.bridge.tool_wait,
            "dsh_steer": self.bridge.tool_steer,
            "dsh_fork_review": self.bridge.tool_fork_review,
            "dsh_interrupt": self.bridge.tool_interrupt,
            "dsh_close": self.bridge.tool_close,
            "dsh_task_report": self.bridge.tool_task_report,
        }
        fn = handlers.get(name)
        if fn is None:
            raise ValueError(f"Unknown tool: {name}")
        return fn(args or {})

    def handle_request(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        if req_id is None:
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "dsh-bridge", "version": "0.3.0"},
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SCHEMAS}}
        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") or {}
            try:
                res = self._dispatch_tool(tool_name, tool_args)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def serve_forever(self) -> None:
        try:
            for raw in sys.stdin:
                line = raw.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception as exc:
                    self._write_json(
                        {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}}
                    )
                    continue
                if isinstance(msg, dict):
                    resp = self.handle_request(msg)
                    if resp is not None:
                        self._write_json(resp)
        finally:
            self.bridge.shutdown()


def main() -> None:
    bridge = DSHBridge()
    server = MCPStdioServer(bridge)
    server.serve_forever()


if __name__ == "__main__":
    main()
