"""Settings that stick between runs, saved as JSON in the user's app data folder."""

import json
import os
import sys
from pathlib import Path

VERSION = 2

DEFAULTS = {
    "version": VERSION,
    "hotkey": "<f8>",
    "seconds": 30,
    "bitrate": "auto",    # or a number in Mbps
    "size": "auto",       # "auto" = best the device can do (up to 4K), or e.g. "1920x1080"
    "fps": 60,            # only used when size isn't auto
    "encoder": "auto",
    "source": None,
    "audio": "auto",
    "out": str(Path.home() / "Videos" / "Cliptoon"),
    "autoClip": False,    # save clips by itself when Splatoon events happen
    "autoEvents": None,   # per event: {"on": bool, "seconds": int} (see autoClip.EVENT_DEFAULTS)
    "autoSplatStreak": 1, # only clip splats once this many land within the splat clip length
    "folderLimitGb": 25,  # delete oldest clips past this, 0 = off (see clipLimit.py)
    "discord": "free",    # which Discord upload limit to compress for (see compress.DISCORD_LIMITS)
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
        saved = json.loads(settingsPath().read_text())
    except (OSError, ValueError):
        return data  # first run or broken file: use defaults
    if saved.get("version", 1) < 2:
        # v1 saved the old fixed defaults (1080p, 35 Mbps); switch those to auto.
        for key in ("size", "fps", "bitrate"):
            saved.pop(key, None)
    saved["version"] = VERSION
    data.update(saved)
    return data


def save(data: dict):
    path = settingsPath()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2))
