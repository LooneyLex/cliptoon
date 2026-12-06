"""Entry point for the packaged app (PyInstaller builds Cliptoon.exe from this).

    Cliptoon.exe                      open the app window
    Cliptoon.exe --selftest out.txt   check the build works (used by the GitHub build)
"""

import importlib
import re
import sys
import tempfile
import time
import traceback
from pathlib import Path


def selftest(reportPath: str) -> int:
    """Record a few seconds of the test pattern, save a clip, compress it, make its preview.
    Writes a report (a windowed .exe has no console) and returns an exit code."""
    lines = []
    log = lines.append
    try:
        from cliptoon import __version__, compress, devices, recorder, settings
        from cliptoon.ffmpegTools import findFfmpeg, pickEncoder
        log(f"Cliptoon {__version__}")

        importlib.import_module("cliptoon.gui")  # is PySide6 bundled correctly?
        from pynput import keyboard
        keyboard.HotKey.parse("<ctrl>+<f8>")
        log("GUI + hotkey libraries load")

        from cliptoon.splatoonEvents import SplatoonDetector  # auto-clip HUD refs bundled?
        if not SplatoonDetector.ready():
            raise RuntimeError("Auto-clip HUD reference images missing")
        SplatoonDetector().feed(bytes(960 * 540 * 3))
        log("Auto-clip detector loads")

        ffmpeg = findFfmpeg()
        log(f"FFmpeg: {ffmpeg}")
        if getattr(sys, "frozen", False) and not ffmpeg.startswith(sys._MEIPASS):
            raise RuntimeError("Not using the bundled FFmpeg")

        videos, audios = devices.listDevices(ffmpeg)
        log(f"Devices: {len(videos)} video, {len(audios)} audio")

        encoder = pickEncoder(ffmpeg)
        log(f"Encoder: {encoder}")

        work = Path(tempfile.mkdtemp(prefix="cliptoonSelftest"))
        cfg = dict(settings.DEFAULTS, size="1280x720", fps=30, seconds=5, out=str(work))
        from cliptoon import liveFeed
        live = liveFeed.LiveFeed()
        log(f"Game window sound: {'ok' if live.hasSound else 'MISSING (sounddevice/PortAudio)'}")
        buf = recorder.startBuffer(ffmpeg, devices.TEST_SOURCE, "test", encoder, cfg, log=log, live=live)
        try:
            time.sleep(7)
            log(f"Game window frames: {live.frameId}")
            if not live.frameId or not live.hasSound:
                raise RuntimeError("Game window feed isn't working")
            clip = buf.saveClip()
            speed = re.findall(r"speed=\s*([\d.]+)x", buf.lastLog(5))
            log(f"Encoding speed: {speed[-1] + 'x' if speed else 'unknown'} (needs ~1x to keep up)")
        finally:
            buf.stop()
            live.close()
        info = compress.probe(ffmpeg, clip)
        log(f"Clip: {clip.name}, {info['duration']:.1f}s, {info['width']}x{info['height']}, audio={info['audio']}")
        if not 4 <= info["duration"] <= 8 or not info["audio"]:
            raise RuntimeError("Clip looks wrong")

        # The clip is already tiny, so call the encoder directly to test compressing.
        small = work / "small.mp4"
        compress._encode(ffmpeg, encoder, clip, small, 800, 64, 480, 30, info["duration"], None)
        log(f"Compress: {small.stat().st_size / 1e6:.2f} MB at 480p30")
        twClip, twDesc = compress.compressForTwitter(ffmpeg, encoder, clip)
        log(f"Compress for Twitter: {twDesc}")

        from cliptoon import previews
        if not previews.makeThumb(ffmpeg, clip):
            raise RuntimeError("Couldn't make a thumbnail")
        preview = previews.makePreview(ffmpeg, clip)
        frames = previews.loadFrames(preview) if preview else []
        log(f"Preview: {len(frames)} frames")
        if not frames:
            raise RuntimeError("Couldn't make a hover preview")
        from cliptoon import clipLimit
        limitDir = work / "limit"
        limitDir.mkdir()
        for name in ("Cliptoon 2026-01-01 001.mp4", "Cliptoon 2026-01-01 001 discord.mp4",
                     "Cliptoon 2026-01-02 001.mp4", "not ours.mp4"):
            (limitDir / name).write_bytes(b"0" * 1_000_000)
        gone = clipLimit.enforce(limitDir, 1.5e6 / clipLimit.GB)[0]
        left = sorted(p.name for p in limitDir.iterdir())
        log(f"Folder limit: deleted {gone}, kept {left}")
        if left != ["Cliptoon 2026-01-02 001.mp4", "not ours.mp4"]:
            raise RuntimeError("Folder limit deleted the wrong files")
        log("SELFTEST OK")
        code = 0
    except Exception:
        log(traceback.format_exc())
        log("SELFTEST FAILED")
        code = 1
    Path(reportPath).write_text("\n".join(lines), encoding="utf-8")
    return code


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2]))
    from cliptoon.gui import main
    main()
