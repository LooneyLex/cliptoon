"""Shared startup logic for the CLI and the app window: clean up settings,
pick audio, and start the replay buffer at the best mode the device accepts."""

import itertools
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import clipLimit, devices, settings
from .autoClip import EVENTS
from .ffmpegTools import autoBitrate
from .hotkeys import validHotkey
from .replayBuffer import ReplayBuffer

# Tried top to bottom until one works. 4K/1440p only with a GPU encoder (CPU can't keep up).
HIGH_MODES = [("3840x2160", 60), ("3840x2160", 30), ("2560x1440", 60)]
NORMAL_MODES = [("1920x1080", 60), ("1920x1080", 30), ("1280x720", 60), ("1280x720", 30)]

BUFFER_ROOT = Path(tempfile.gettempdir()) / "cliptoonBuffer"
_runIds = itertools.count()


def newBufferDir() -> Path:
    """Each recording gets its own temp folder, so a stopping session can't mix
    chunks into a new one. Also clears folders left behind by crashed runs."""
    prefix = f"{os.getpid()}_"
    if BUFFER_ROOT.exists():
        for old in BUFFER_ROOT.iterdir():
            if not old.name.startswith(prefix):
                shutil.rmtree(old, ignore_errors=True)
    return BUFFER_ROOT / f"{prefix}{next(_runIds)}"


def cleanSettings(cfg: dict) -> list[str]:
    """Fix bad values in place. Returns warnings to show the user."""
    warnings = []
    if str(cfg["bitrate"]).lower() != "auto":
        try:
            cfg["bitrate"] = max(1, int(cfg["bitrate"]))
        except ValueError:
            warnings.append(f'Bitrate "{cfg["bitrate"]}" isn\'t a number, using auto.')
            cfg["bitrate"] = "auto"
    else:
        cfg["bitrate"] = "auto"
    if cfg["size"] != "auto" and not re.fullmatch(r"\d+x\d+", str(cfg["size"])):
        warnings.append(f'Size "{cfg["size"]}" should look like 1920x1080, using auto.')
        cfg["size"] = "auto"
    cfg["seconds"] = max(settings.MIN_SECONDS, min(settings.MAX_SECONDS, int(cfg["seconds"])))
    try:
        cfg["folderLimitGb"] = max(0, min(clipLimit.MAX_GB, int(cfg["folderLimitGb"])))
    except (TypeError, ValueError):
        warnings.append(f'Folder limit "{cfg["folderLimitGb"]}" isn\'t a number, turning it off.')
        cfg["folderLimitGb"] = 0  # off is the safe side: never delete clips on a typo
    try:
        ok = validHotkey(cfg["hotkey"])
    except Exception:
        ok = True  # pynput not usable here; don't block on it
    if not ok:
        warnings.append(f'Hotkey "{cfg["hotkey"]}" isn\'t valid, using F8.')
        cfg["hotkey"] = settings.DEFAULTS["hotkey"]
    cfg["autoClip"] = bool(cfg["autoClip"])
    if not isinstance(cfg["autoEvents"], list):
        cfg["autoEvents"] = list(settings.DEFAULTS["autoEvents"])
    cfg["autoEvents"] = [e for e in cfg["autoEvents"] if e in EVENTS]
    return warnings


def resolveAudio(source: str, choice: str, audios: list[str]) -> str | None:
    """choice is "auto", "none" or a device name. Returns the device to use (or None)."""
    if source == devices.TEST_SOURCE:
        return "test"
    if choice == "none":
        return None
    if choice == "auto":
        return devices.pickAudioFor(source, audios)
    return choice


def bitrateFor(cfg: dict, size, fps) -> int:
    return autoBitrate(size, fps) if cfg["bitrate"] == "auto" else cfg["bitrate"]


def modesToTry(cfg: dict, source: str, encoder: str) -> list:
    if source == devices.TEST_SOURCE:
        modes = [("1920x1080" if cfg["size"] == "auto" else cfg["size"], cfg["fps"])]
    elif cfg["size"] != "auto":
        modes = [(cfg["size"], cfg["fps"])] + NORMAL_MODES + [(None, None)]
    else:
        modes = (HIGH_MODES if encoder != "libx264" else []) + NORMAL_MODES + [(None, None)]
    return list(dict.fromkeys(modes))  # dedupe, keep order


def startBuffer(ffmpeg: str, source: str, audio: str | None, encoder: str, cfg: dict,
                log=print, live=None) -> ReplayBuffer:
    """Start recording at the best mode the device accepts. Raises if none work.
    The returned buffer has .modeText like "1920x1080@60 @ 35 Mbps"."""
    lastLog = ""
    for size, fps in modesToTry(cfg, source, encoder):
        inArgs = devices.inputArgs(source, None if audio == "test" else audio, size, fps)
        # Sound is in the last FFmpeg input (the test source has separate picture + sound inputs).
        liveArgs = live.ffmpegArgs(inArgs.count("-i") - 1 if audio else None) if live else None
        buf = ReplayBuffer(ffmpeg, inArgs, audio is not None, encoder, bitrateFor(cfg, size, fps),
                           fps or cfg["fps"], cfg["seconds"], newBufferDir(), Path(cfg["out"]),
                           liveArgs=liveArgs)
        buf.start()
        if buf.waitUntilRecording():
            mode = f"{size}@{fps}" if size else "device default"
            buf.modeText = f"{mode} @ {buf.bitrateMbps} Mbps"
            return buf
        lastLog = buf.lastLog()
        buf.stop()
        log(f"  {size}@{fps} not supported, trying next..." if size else "  device default failed")
    raise RuntimeError("FFmpeg failed to start:\n" + lastLog)
