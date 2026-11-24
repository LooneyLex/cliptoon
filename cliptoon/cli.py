"""Command-line version of Cliptoon. A real window (PySide6) comes later.

    python -m cliptoon --list-devices
    python -m cliptoon                     # auto-pick capture card
    python -m cliptoon --source "USB Video" --seconds 60
    python -m cliptoon --source test       # fake input, no hardware

Settings (hotkey, clip length, etc.) are remembered between runs.
Flags change them and get saved too.
"""

import argparse
import tempfile
import threading
from pathlib import Path

from . import devices, settings
from .ffmpegTools import findFfmpeg, pickEncoder
from .hotkeys import Hotkey, captureHotkey, prettyHotkey, validHotkey
from .replayBuffer import ReplayBuffer

HELP = """Commands:
  Enter          save a clip
  key            change the clip hotkey (then press the new key)
  length 60      change clip length in seconds
  settings       show current settings
  quit           stop"""


def parseArgs():
    p = argparse.ArgumentParser(prog="cliptoon", description="Clip your capture card.")
    p.add_argument("--list-devices", action="store_true", help="show capture devices and quit")
    p.add_argument("--source", help='video device name, or "test" for a fake input')
    p.add_argument("--audio", help='audio device name, "auto", or "none"')
    p.add_argument("--seconds", type=int, help="clip length")
    p.add_argument("--bitrate", type=int, help="Mbps")
    p.add_argument("--size", help="capture resolution, e.g. 1920x1080")
    p.add_argument("--fps", type=int)
    p.add_argument("--encoder", help="auto, h264_nvenc, h264_qsv, h264_amf, libx264")
    p.add_argument("--hotkey", help='global hotkey, e.g. "<f8>" or "<ctrl>+<shift>+c"')
    p.add_argument("--out", help="clip folder")
    p.add_argument("--reset", action="store_true", help="forget saved settings")
    return p.parse_args()


def loadSettings(args) -> dict:
    cfg = dict(settings.DEFAULTS) if args.reset else settings.load()
    for key in settings.DEFAULTS:
        val = getattr(args, key, None)
        if val is not None:
            cfg[key] = val
    cfg["seconds"] = max(settings.MIN_SECONDS, min(settings.MAX_SECONDS, int(cfg["seconds"])))
    if not validHotkeySafe(cfg["hotkey"]):
        print(f'Hotkey "{cfg["hotkey"]}" isn\'t valid, using F8.')
        cfg["hotkey"] = settings.DEFAULTS["hotkey"]
    settings.save(cfg)
    return cfg


def validHotkeySafe(combo: str) -> bool:
    try:
        return validHotkey(combo)
    except Exception:
        return True  # pynput not usable here; don't block on it


def main():
    args = parseArgs()
    cfg = loadSettings(args)
    ffmpeg = findFfmpeg()
    videos, audios = devices.listDevices(ffmpeg)

    if args.list_devices:
        print("Video devices:", *videos or ["(none)"], sep="\n  ")
        print("Audio devices:", *audios or ["(none)"], sep="\n  ")
        return

    source = cfg["source"] if cfg["source"] in videos + [devices.TEST_SOURCE] else devices.pickVideo(videos)
    if not source:
        print('No capture device found. Use --list-devices, or --source test for a fake input.')
        return

    if source == devices.TEST_SOURCE:
        audio = "test"
    elif cfg["audio"] == "none":
        audio = None
    elif cfg["audio"] == "auto":
        audio = devices.pickAudioFor(source, audios)
    else:
        audio = cfg["audio"]

    encoder = pickEncoder(ffmpeg) if cfg["encoder"] == "auto" else cfg["encoder"]
    print(f"Video:   {source}")
    print(f"Audio:   {audio or '(none - use --audio to pick one)'}")
    print(f"Encoder: {encoder} @ {cfg['bitrate']} Mbps")

    def makeBuffer(size, fps):
        inArgs = devices.inputArgs(source, None if audio == "test" else audio, size, fps)
        return ReplayBuffer(ffmpeg, inArgs, audio is not None, encoder, cfg["bitrate"],
                            fps or cfg["fps"], cfg["seconds"],
                            Path(tempfile.gettempdir()) / "cliptoonBuffer", Path(cfg["out"]))

    # Not every device does 1080p60. Try the saved mode, then common ones,
    # then whatever the device picks by itself.
    modes = [(cfg["size"], cfg["fps"]), ("1920x1080", 60), ("1920x1080", 30),
             ("1280x720", 60), ("1280x720", 30), (None, None)]
    buf = None
    for size, fps in dict.fromkeys(modes):  # dedupe, keep order
        buf = makeBuffer(size, fps)
        buf.start()
        if buf.waitUntilRecording():
            print(f"Mode:    {f'{size}@{fps}' if size else 'device default'}")
            break
        buf.stop()
        print(f"  {size}@{fps} not supported, trying next..." if size else "  device default failed")
    else:
        print("FFmpeg failed to start:\n" + buf.lastLog())
        return

    saving = threading.Lock()

    def save():
        if not saving.acquire(blocking=False):
            return  # already saving, ignore double presses
        try:
            print("Saving clip...")
            print(f"Saved: {buf.saveClip()}")
        except Exception as e:
            print(f"Error: {e}")
        finally:
            saving.release()

    hotkey = Hotkey(cfg["hotkey"], lambda: threading.Thread(target=save, daemon=True).start())
    try:
        hotkey.start()
    except Exception as e:  # e.g. no display on Linux/WSL
        print(f"(Global hotkey unavailable: {e})")
        hotkey = None

    def changeKey():
        if not hotkey:
            print("Global hotkeys don't work on this system.")
            return
        print("Press the new hotkey (Ctrl/Alt/Shift combos work)...")
        hotkey.stop()  # so pressing the old key now doesn't save a clip
        new = captureHotkey()
        if new and validHotkey(new):
            cfg["hotkey"] = new
            settings.save(cfg)
            print(f"Hotkey is now {prettyHotkey(new)}")
        else:
            print("No key pressed, keeping the old one.")
        hotkey.change(cfg["hotkey"])

    def changeLength(text: str):
        try:
            secs = int(text)
        except ValueError:
            print("Usage: length 60")
            return
        if not settings.MIN_SECONDS <= secs <= settings.MAX_SECONDS:
            print(f"Pick between {settings.MIN_SECONDS} and {settings.MAX_SECONDS} seconds.")
            return
        cfg["seconds"] = secs
        settings.save(cfg)
        buf.setSeconds(secs)
        print(f"Clips are now {secs}s long.")

    keyText = f"{prettyHotkey(cfg['hotkey'])} or Enter" if hotkey else "Enter"
    print(f"\nRecording. Press {keyText} to save the last {cfg['seconds']}s.")
    print(f"Clips go to: {cfg['out']}")
    print('Type "help" for commands.\n')

    try:
        while buf.isRunning():
            cmd, _, rest = input().strip().partition(" ")
            cmd = cmd.lower()
            if cmd == "":
                save()
            elif cmd in ("key", "hotkey"):
                changeKey()
            elif cmd in ("length", "len", "seconds"):
                changeLength(rest.strip())
            elif cmd == "settings":
                print(f"  hotkey: {prettyHotkey(cfg['hotkey'])}\n  length: {cfg['seconds']}s\n"
                      f"  bitrate: {cfg['bitrate']} Mbps\n  folder: {cfg['out']}\n"
                      f"  saved in: {settings.settingsPath()}")
            elif cmd in ("quit", "exit", "q"):
                break
            else:
                print(HELP)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        if not buf.isRunning():
            print("Recording stopped unexpectedly:\n" + buf.lastLog())
        print("Stopping...")
        if hotkey:
            hotkey.stop()
        buf.stop()
