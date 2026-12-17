"""User-level background daemon service generator & controller (systemd --user / launchd)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .config import get_nina_home

SERVICE_LABEL = "dev.nina.daemon"


def _resolve_nina_command() -> list[str]:
    exe = Path(sys.executable).parent / "nina"
    if exe.exists() and exe.is_file():
        return [str(exe), "daemon"]
    return [sys.executable, "-m", "nina.cli", "daemon"]


def render_service_manifest(
    *,
    interval_seconds: int = 300,
    platform_name: str | None = None,
    nina_home: Path | None = None,
) -> dict[str, Any]:
    """Generate the platform-native systemd unit (Linux) or launchd plist (macOS)."""
    plat = (platform_name or sys.platform).lower()
    home = Path(nina_home or get_nina_home()).expanduser().resolve()
    log_dir = home / "logs"
    cmd = [*_resolve_nina_command(), "--interval", str(max(30, int(interval_seconds)))]

    if plat == "darwin":
        plist_path = Path.home() / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"
        args_xml = "\n".join(f"    <string>{a}</string>" for a in cmd)
        content = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0">\n'
            "<dict>\n"
            f"  <key>Label</key><string>{SERVICE_LABEL}</string>\n"
            "  <key>ProgramArguments</key>\n"
            "  <array>\n"
            f"{args_xml}\n"
            "  </array>\n"
            "  <key>EnvironmentVariables</key>\n"
            "  <dict>\n"
            f"    <key>NINA_HOME</key><string>{home}</string>\n"
            "  </dict>\n"
            "  <key>RunAtLoad</key><true/>\n"
            "  <key>KeepAlive</key><true/>\n"
            f"  <key>StandardOutPath</key><string>{log_dir / 'daemon.out.log'}</string>\n"
            f"  <key>StandardErrorPath</key><string>{log_dir / 'daemon.err.log'}</string>\n"
            "</dict>\n"
            "</plist>\n"
        )
        return {"platform": "darwin", "path": plist_path, "content": content, "command": cmd}

    unit_path = Path.home() / ".config" / "systemd" / "user" / "nina-daemon.service"
    exec_start = " ".join(cmd)
    content = (
        "[Unit]\n"
        "Description=Nina Autonomous EVI Watcher Daemon\n"
        "After=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"Environment=NINA_HOME={home}\n"
        f"ExecStart={exec_start}\n"
        "Restart=on-failure\n"
        "RestartSec=10\n\n"
        "[Install]\n"
        "WantedBy=default.target\n"
    )
    return {"platform": "linux", "path": unit_path, "content": content, "command": cmd}


def install_service(*, interval_seconds: int = 300, activate: bool = True) -> dict[str, Any]:
    spec = render_service_manifest(interval_seconds=interval_seconds)
    manifest_path: Path = spec["path"]
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    (get_nina_home() / "logs").mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(spec["content"], encoding="utf-8")

    activated = False
    activation_note = "Manifest written."
    if activate:
        if spec["platform"] == "darwin" and shutil.which("launchctl"):
            subprocess.run(["launchctl", "unload", str(manifest_path)], capture_output=True, text=True)
            proc = subprocess.run(["launchctl", "load", str(manifest_path)], capture_output=True, text=True)
            activated = proc.returncode == 0
            activation_note = "launchctl loaded." if activated else (proc.stderr or proc.stdout).strip()
        elif spec["platform"] == "linux" and shutil.which("systemctl"):
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, text=True)
            proc = subprocess.run(
                ["systemctl", "--user", "enable", "--now", "nina-daemon.service"],
                capture_output=True,
                text=True,
            )
            activated = proc.returncode == 0
            activation_note = (
                "systemd user service enabled and started."
                if activated
                else ((proc.stderr or proc.stdout).strip() or "systemd --user session unavailable; unit file written.")
            )
    return {
        "ok": True,
        "platform": spec["platform"],
        "manifest_path": str(manifest_path),
        "activated": activated,
        "note": activation_note,
    }


def uninstall_service() -> dict[str, Any]:
    spec = render_service_manifest()
    manifest_path: Path = spec["path"]
    if spec["platform"] == "darwin" and shutil.which("launchctl") and manifest_path.exists():
        subprocess.run(["launchctl", "unload", str(manifest_path)], capture_output=True, text=True)
    elif spec["platform"] == "linux" and shutil.which("systemctl"):
        subprocess.run(["systemctl", "--user", "disable", "--now", "nina-daemon.service"], capture_output=True, text=True)
    removed = False
    if manifest_path.exists():
        manifest_path.unlink()
        removed = True
    return {"ok": True, "platform": spec["platform"], "manifest_path": str(manifest_path), "removed": removed}


def service_status() -> dict[str, Any]:
    spec = render_service_manifest()
    manifest_path: Path = spec["path"]
    active = False
    detail = "not installed"
    if manifest_path.exists():
        detail = "installed (inactive)"
        if spec["platform"] == "darwin" and shutil.which("launchctl"):
            proc = subprocess.run(["launchctl", "list", SERVICE_LABEL], capture_output=True, text=True)
            active = proc.returncode == 0
            detail = "running (launchd)" if active else "installed (stopped)"
        elif spec["platform"] == "linux" and shutil.which("systemctl"):
            proc = subprocess.run(["systemctl", "--user", "is-active", "nina-daemon.service"], capture_output=True, text=True)
            state = (proc.stdout or "").strip()
            active = proc.returncode == 0 and state == "active"
            detail = f"systemd user unit: {state or 'installed'}"
    return {
        "platform": spec["platform"],
        "manifest_path": str(manifest_path),
        "installed": manifest_path.exists(),
        "active": active,
        "detail": detail,
        "pid": os.getpid(),
    }
