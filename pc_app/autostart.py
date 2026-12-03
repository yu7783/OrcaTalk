"""Windows Startup shortcut helper for OrcaTalk PC background residency."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

from backend.config import BASE_DIR

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def get_startup_shortcut_path(startup_dir: Optional[Path] = None) -> Path:
    if startup_dir is not None:
        base = Path(startup_dir)
    else:
        appdata = os.environ.get("APPDATA")
        if appdata:
            base = Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        else:
            base = (
                Path.home()
                / "AppData"
                / "Roaming"
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
                / "Startup"
            )
    return base / "OrcaTalk.lnk"


def is_autostart_enabled(startup_dir: Optional[Path] = None) -> bool:
    try:
        return get_startup_shortcut_path(startup_dir).exists()
    except OSError:
        return False


def _resolve_pythonw() -> str:
    found = shutil.which("pythonw")
    if found:
        return found
    candidate = Path(sys.executable).with_name("pythonw.exe")
    if candidate.exists():
        return str(candidate)
    return sys.executable


def set_autostart_enabled(enabled: bool, startup_dir: Optional[Path] = None) -> bool:
    """Create or remove the Windows Startup shortcut launching run_pc.py --background."""
    lnk_path = get_startup_shortcut_path(startup_dir)
    if not enabled:
        if lnk_path.exists():
            lnk_path.unlink()
        return False

    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    run_pc = BASE_DIR / "run_pc.py"
    icon_path = BASE_DIR / "assets" / "icons" / "orcatalk.ico"
    target_exe = _resolve_pythonw()

    if sys.platform != "win32":
        lnk_path.write_text(f'"{target_exe}" "{run_pc}" --background\n', encoding="utf-8")
        return True

    env = os.environ.copy()
    env["MOMO_LNK_PATH"] = str(lnk_path)
    env["MOMO_TARGET_EXE"] = target_exe
    env["MOMO_RUN_ARGS"] = f'"{run_pc}" --background'
    env["MOMO_WORK_DIR"] = str(BASE_DIR)
    env["MOMO_ICON_PATH"] = f"{icon_path},0" if icon_path.exists() else ""

    ps_script = (
        "$sh = New-Object -ComObject WScript.Shell; "
        "$sc = $sh.CreateShortcut($env:MOMO_LNK_PATH); "
        "$sc.TargetPath = $env:MOMO_TARGET_EXE; "
        "$sc.Arguments = $env:MOMO_RUN_ARGS; "
        "$sc.WorkingDirectory = $env:MOMO_WORK_DIR; "
        "if ($env:MOMO_ICON_PATH) { $sc.IconLocation = $env:MOMO_ICON_PATH }; "
        "$sc.Description = 'OrcaTalk Background Resident'; "
        "$sc.WindowStyle = 7; "
        "$sc.Save()"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        env=env,
        capture_output=True,
        text=True,
        creationflags=_NO_WINDOW,
        timeout=15,
    )
    if proc.returncode != 0 or not lnk_path.exists():
        raise RuntimeError(proc.stderr.strip() or "Failed to create Windows Startup shortcut")
    return True
