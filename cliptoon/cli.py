"""Terminal version of Cliptoon (the app window is in gui.py).

    python -m cliptoon --cli --list-devices
    python -m cliptoon --cli                       # auto-pick capture card
    python -m cliptoon --cli --source "USB Video" --seconds 60
    python -m cliptoon --cli --source test         # fake input, no hardware

Settings (hotkey, clip length, etc.) are remembered between runs.
Flags change them and get saved too.
"""

import argparse
import threading

from pathlib import Path

from . import clipLimit, devices, recorder, settings
from .ffmpegTools import findFfmpeg, pickEncoder
from .hotkeys import Hotkey, captureHotkey, prettyHotkey, validHotkey

HELP = """Commands:
  Enter          save a clip
  key            change the clip hotkey (then press the new key)
  length 60      change clip length in seconds
  limit 50       clip folder limit in GB, oldest clips get deleted past it (0 = off)
  settings       show current settings
  quit           stop"""


def parseArgs(argv=None):
    p = argparse.ArgumentParser(prog="cliptoon --cli", description="Clip your capture card.")
    p.add_argument("--list-devices", action="store_true", help="show capture devices and quit")
    p.add_argument("--source", help='video device name, or "test" for a fake input')
    p.add_argument("--audio", help='audio device name, "auto", or "none"')
    p.add_argument("--seconds", type=int, help="clip length")
    p.add_argument("--bitrate", help='Mbps, or "auto" (default, scales with resolution)')
    p.add_argument("--size", help='"auto" (default, up to 4K) or a resolution like 1920x1080')
    p.add_argument("--fps", type=int)
    p.add_argument("--encoder", help="auto, h264_nvenc, h264_qsv, h264_amf, libx264")
    p.add_argument("--hotkey", help='global hotkey, e.g. "<f8>" or "<ctrl>+<shift>+c"')
    p.add_argument("--out", help="clip folder")
    p.add_argument("--folder-limit", dest="folderLimitGb", type=int, metavar="GB",
                   help="delete the oldest clips when the folder goes over this (0 = off)")
    p.add_argument("--reset", action="store_true", help="forget saved settings")
    return p.parse_args(argv)


def loadSettings(args) -> dict:
    cfg = dict(settings.DEFAULTS) if args.reset else settings.load()
    for key in settings.DEFAULTS:
        val = getattr(args, key, None)
        if val is not None:
            cfg[key] = val
    for warning in recorder.cleanSettings(cfg):
        print(warning)
    settings.save(cfg)
    return cfg


def main(argv=None):
    args = parseArgs(argv)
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
    audio = recorder.resolveAudio(source, cfg["audio"], audios)

    encoder = pickEncoder(ffmpeg) if cfg["encoder"] == "auto" else cfg["encoder"]
    print(f"Video:   {source}")
    print(f"Audio:   {audio or '(none - use --audio to pick one)'}")
    print(f"Encoder: {encoder}")

    try:
        buf = recorder.startBuffer(ffmpeg, source, audio, encoder, cfg)
    except RuntimeError as e:
        print(e)
        return
    print(f"Mode:    {buf.modeText}")

    saving = threading.Lock()

    def save():
        if not saving.acquire(blocking=False):
            return  # already saving, ignore double presses
        try:
            print("Saving clip...")
            print(f"Saved: {buf.saveClip()}")
            count, freed = clipLimit.enforce(Path(cfg["out"]), cfg["folderLimitGb"])
            if count:
                print(clipLimit.describe(count, freed))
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

    def changeLimit(text: str):
        try:
            gb = int(text)
        except ValueError:
            print("Usage: limit 50   (GB, 0 = off)")
            return
        gb = max(0, min(clipLimit.MAX_GB, gb))
        doomed = clipLimit.toDelete(Path(cfg["out"]), gb)
        if doomed:
            gone = sum(size for _, size in doomed) / clipLimit.GB
            answer = input(f"That deletes the {len(doomed)} oldest clips ({gone:.1f} GB) now. Type yes to go ahead: ")
            if answer.strip().lower() != "yes":
                print("Kept the old limit.")
                return
        cfg["folderLimitGb"] = gb
        settings.save(cfg)
        count, freed = clipLimit.enforce(Path(cfg["out"]), gb)
        print(f"Folder limit is now {gb} GB." if gb else "Folder limit is off.")
        if count:
            print(clipLimit.describe(count, freed))

    # Already over the limit (e.g. first run with it)? Ask before the next save deletes anything.
    doomed = clipLimit.toDelete(Path(cfg["out"]), cfg["folderLimitGb"])
    if doomed:
        total = clipLimit.folderSize(Path(cfg["out"])) / clipLimit.GB
        gone = sum(size for _, size in doomed) / clipLimit.GB
        print(f"Your clips take up {total:.1f} GB, over the {cfg['folderLimitGb']} GB folder limit.")
        answer = input(f"Type yes to delete the {len(doomed)} oldest ({gone:.1f} GB), "
                       f"or Enter to raise the limit to {int(total) + 1} GB: ")
        if answer.strip().lower() == "yes":
            print(clipLimit.describe(*clipLimit.enforce(Path(cfg["out"]), cfg["folderLimitGb"])))
        else:
            cfg["folderLimitGb"] = int(total) + 1
            settings.save(cfg)
            print(f"Folder limit is now {cfg['folderLimitGb']} GB.")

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
            elif cmd == "limit":
                changeLimit(rest.strip())
            elif cmd == "settings":
                print(f"  hotkey: {prettyHotkey(cfg['hotkey'])}\n  length: {cfg['seconds']}s\n"
                      f"  bitrate: {buf.bitrateMbps} Mbps ({cfg['bitrate']})\n  folder: {cfg['out']}\n"
                      f"  folder limit: {cfg['folderLimitGb'] or 'off'}{' GB' if cfg['folderLimitGb'] else ''}"
                      f" (using {clipLimit.folderSize(Path(cfg['out'])) / clipLimit.GB:.1f} GB)\n"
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
