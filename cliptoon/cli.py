"""Command-line version of Cliptoon. A real window (PySide6) comes later.

    python -m cliptoon --list-devices
    python -m cliptoon                     # auto-pick capture card
    python -m cliptoon --source "USB Video" --seconds 60
    python -m cliptoon --source test       # fake input, no hardware
"""

import argparse
import tempfile
import threading
import time
from pathlib import Path

from . import devices
from .ffmpegTools import findFfmpeg, pickEncoder
from .replayBuffer import ReplayBuffer


def parseArgs():
    p = argparse.ArgumentParser(prog="cliptoon", description="Clip your capture card.")
    p.add_argument("--list-devices", action="store_true", help="show capture devices and quit")
    p.add_argument("--source", help='video device name, or "test" for a fake input')
    p.add_argument("--audio", default="auto", help='audio device name, "auto", or "none"')
    p.add_argument("--seconds", type=int, default=30, help="clip length (default 30)")
    p.add_argument("--bitrate", type=int, default=35, help="Mbps (default 35)")
    p.add_argument("--size", default="1920x1080", help="capture resolution")
    p.add_argument("--fps", type=int, default=60)
    p.add_argument("--encoder", default="auto", help="auto, h264_nvenc, h264_qsv, h264_amf, libx264")
    p.add_argument("--hotkey", default="<f8>", help="global hotkey, pynput format (default <f8>)")
    p.add_argument("--out", default=str(Path.home() / "Videos" / "Cliptoon"), help="clip folder")
    return p.parse_args()


def startHotkey(combo: str, onPress):
    try:
        from pynput import keyboard
        listener = keyboard.GlobalHotKeys({combo: onPress})
        listener.start()
        return True
    except Exception as e:  # e.g. no display on Linux/WSL
        print(f"(Global hotkey unavailable: {e})")
        return False


def main():
    args = parseArgs()
    ffmpeg = findFfmpeg()
    videos, audios = devices.listDevices(ffmpeg)

    if args.list_devices:
        print("Video devices:", *videos or ["(none)"], sep="\n  ")
        print("Audio devices:", *audios or ["(none)"], sep="\n  ")
        return

    source = args.source or devices.pickVideo(videos)
    if not source:
        print('No capture device found. Use --list-devices, or --source test for a fake input.')
        return

    if source == devices.TEST_SOURCE:
        audio = "test"
    elif args.audio == "none":
        audio = None
    elif args.audio == "auto":
        audio = devices.pickAudioFor(source, audios)
    else:
        audio = args.audio

    encoder = pickEncoder(ffmpeg) if args.encoder == "auto" else args.encoder
    print(f"Video:   {source}")
    print(f"Audio:   {audio or '(none - use --audio to pick one)'}")
    print(f"Encoder: {encoder} @ {args.bitrate} Mbps")

    def makeBuffer(size, fps):
        inArgs = devices.inputArgs(source, None if audio == "test" else audio, size, fps)
        return ReplayBuffer(ffmpeg, inArgs, audio is not None, encoder, args.bitrate,
                            fps or args.fps, args.seconds,
                            Path(tempfile.gettempdir()) / "cliptoonBuffer", Path(args.out))

    buf = makeBuffer(args.size, args.fps)
    buf.start()
    time.sleep(3)
    if not buf.isRunning():
        # Device might not support the requested size/fps. Let it pick its own.
        print(f"Couldn't start at {args.size}@{args.fps}, retrying with device defaults...")
        buf = makeBuffer(None, None)
        buf.start()
        time.sleep(3)
        if not buf.isRunning():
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

    hotkeyOk = startHotkey(args.hotkey, lambda: threading.Thread(target=save, daemon=True).start())
    keyText = f"{args.hotkey} or Enter" if hotkeyOk else "Enter"
    print(f"\nRecording. Press {keyText} to save the last {args.seconds}s. Ctrl+C to quit.")
    print(f"Clips go to: {args.out}\n")

    try:
        while buf.isRunning():
            input()
            save()
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        if not buf.isRunning():
            print("Recording stopped unexpectedly:\n" + buf.lastLog())
        print("Stopping...")
        buf.stop()
