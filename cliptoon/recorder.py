"""Shared startup logic for the CLI and the app window: clean up settings,
pick audio, and start the replay buffer at the best mode the device accepts."""

import itertools
import os
import re
import shutil
import tempfile
from pathlib import Path

from . import devices, settings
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
        ok = validHotkey(cfg["hotkey"])
    except Exception:
        ok = True  # pynput not usable here; don't block on it
    if not ok:
        warnings.append(f'Hotkey "{cfg["hotkey"]}" isn\'t valid, using F8.')
        cfg["hotkey"] = settings.DEFAULTS["hotkey"]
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
    elif devices.isVirtualCam(source):
        # A virtual cam only sends what the stream app outputs; asking for other modes just fails.
        modes = [(None, None)]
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


def startForSource(ffmpeg: str, source: str, audioChoice: str, videos: list[str], audios: list[str],
                   encoder: str, cfg: dict, log=print, live=None) -> ReplayBuffer:
    """Start recording from source. If the capture card is busy (a streaming app has it open,
    and Windows only lets one app use a card at a time), record from the streaming app's
    virtual camera instead. The returned buffer has .sourceName and .audioName."""
    try:
        return _startWithAudio(ffmpeg, source, resolveAudio(source, audioChoice, audios),
                               encoder, cfg, log, live, retryMuted=False)
    except RuntimeError as cardError:
        cam = devices.pickVirtualCam(videos)
        if source == devices.TEST_SOURCE or devices.isVirtualCam(source) or not cam:
            raise cardError
        log(f"  Capture card busy, trying {cam}...")
        # "auto" audio pairs the cam with the card's audio input, which Windows lets apps share.
        try:
            buf = _startWithAudio(ffmpeg, cam, resolveAudio(cam, audioChoice, audios), encoder, cfg,
                                  log, live)
        except RuntimeError:
            raise cardError
        buf.modeText += f" · via {cam}"
        return buf


def _startWithAudio(ffmpeg, source, audio, encoder, cfg, log, live, retryMuted=True) -> ReplayBuffer:
    """startBuffer. With retryMuted, if the audio device is what's failing, record without
    sound rather than not at all."""
    try:
        buf = startBuffer(ffmpeg, source, audio, encoder, cfg, log, live)
    except RuntimeError:
        if not retryMuted or audio in (None, "test"):
            raise
        log("  Trying without audio...")
        buf = startBuffer(ffmpeg, source, None, encoder, cfg, log, live)
        audio = None
    buf.sourceName = source
    buf.audioName = "test tone" if audio == "test" else audio
    return buf
