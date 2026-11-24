"""Settings that stick between runs, saved as JSON in the user's app data folder."""

import json
import os
import sys
from pathlib import Path

DEFAULTS = {
    "hotkey": "<f8>",
    "seconds": 30,
    "bitrate": 35,
    "size": "1920x1080",
    "fps": 60,
    "encoder": "auto",
    "source": None,
    "audio": "auto",
    "out": str(Path.home() / "Videos" / "Cliptoon"),
}

MIN_SECONDS, MAX_SECONDS = 5, 300


def settingsPath() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "Cliptoon" / "settings.json"


def load() -> dict:
    data = dict(DEFAULTS)
    try:
        data.update(json.loads(settingsPath().read_text()))
    except (OSError, ValueError):
        pass  # first run or broken file: use defaults
    return data


def save(data: dict):
    path = settingsPath()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
