"""Find FFmpeg and pick the best video encoder this machine supports."""

import shutil
import subprocess
import sys
from pathlib import Path

# Extra args for every FFmpeg call: no console window popping up on Windows, and no
# inherited stdin (a windowed .exe has none, which breaks subprocess otherwise).
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
NO_STDIN = {**HIDDEN, "stdin": subprocess.DEVNULL}

# Tried in order: NVIDIA, Intel, AMD, then CPU as a last resort.
ENCODERS = ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"]


def findFfmpeg() -> str:
    """Bundled copy (bin/ next to the app) > FFmpeg on PATH > imageio-ffmpeg's copy."""
    exe = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    bundled = base / "bin" / exe
    if bundled.exists():
        return str(bundled)
    onPath = shutil.which("ffmpeg")
    if onPath:
        return onPath
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        pass
    raise RuntimeError("FFmpeg not found. Run: pip install imageio-ffmpeg")


def encoderWorks(ffmpeg: str, encoder: str) -> bool:
    """Encode a few blank frames to see if the encoder (and its GPU) actually works."""
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=black:s=1280x720:r=30:d=0.5",
           "-c:v", encoder, "-f", "null", "-"]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=15, **NO_STDIN).returncode == 0
    except Exception:
        return False


def pickEncoder(ffmpeg: str) -> str:
    for enc in ENCODERS:
        if encoderWorks(ffmpeg, enc):
            return enc
    raise RuntimeError("No working H.264 encoder found in FFmpeg.")


def encoderArgs(encoder: str, kbps: int, maxFactor: float = 1.5) -> list[str]:
    """Video encoding args for a target bitrate in kbps. maxFactor caps the peaks
    (1.5 for recording; tighter when we need to hit a file size)."""
    rate = ["-b:v", f"{kbps}k", "-maxrate", f"{int(kbps * maxFactor)}k", "-bufsize", f"{kbps * 2}k"]
    presets = {
        "h264_nvenc": ["-preset", "p5", "-rc", "vbr", "-pix_fmt", "yuv420p"],
        "h264_qsv": ["-preset", "medium", "-pix_fmt", "nv12"],
        "h264_amf": ["-quality", "balanced", "-pix_fmt", "nv12"],
        "libx264": ["-preset", "veryfast", "-pix_fmt", "yuv420p"],
    }
    return ["-c:v", encoder, *presets.get(encoder, []), *rate]


def autoBitrate(size: str | None, fps: int | None) -> int:
    """Mbps that looks good for Splatoon at this mode. 1080p60 = 35, 4K60 ~ 90."""
    if not size:
        return 35  # device picked its own mode, size unknown
    w, h = (int(n) for n in size.lower().split("x"))
    scale = (w * h * (fps or 60)) / (1920 * 1080 * 60)
    return max(8, min(100, round(35 * scale ** 0.7)))
