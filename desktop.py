"""Optional Linux application-menu entry. Keep installation independent of the venv."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def install(root):
    if not sys.platform.startswith("linux"):
        raise SystemExit("The application shortcut requires Linux. Use ./start.py instead.")
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    if not base.is_absolute():
        raise SystemExit("Set XDG_DATA_HOME to an absolute path or unset it.")
    folder = base / "applications"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = folder / "media-recs.desktop"
    script = str(root / "start.py")
    if any(ord(c) < 32 for c in script):
        raise SystemExit("Choose a checkout path without control characters.")
    # Desktop Entry Exec quoting has two escaping passes and no shell.
    script = "".join("\\" + c if c in '\\"$`' else c for c in script)
    script = script.replace("\\", "\\\\").replace("%", "%%")
    entry = f"""[Desktop Entry]
Type=Application
Name=media-recs
Comment=Open your local media library
Exec=python3 "{script}" --desktop
Terminal=true
Icon=applications-multimedia
Categories=AudioVideo;
"""
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / target.name
        path.write_text(entry, encoding="utf-8")
        path.replace(target)
    return target


def open_browser(url):
    try:
        subprocess.run(
            ["xdg-open", url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        print(f"Browser did not open. Open {url} manually in your local browser.", flush=True)
