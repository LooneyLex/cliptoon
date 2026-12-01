"""List capture devices and build FFmpeg input args for them.

On Windows, capture cards and webcams both show up as DirectShow devices,
so any card that works as a "webcam" works here.
"""

import glob
import re
import subprocess
import sys

from .ffmpegTools import NO_STDIN

TEST_SOURCE = "test"  # fake input: test pattern + beep, no hardware needed

# Words that show up in lots of device names and don't help match a card to its audio.
GENERIC_WORDS = {"usb", "video", "audio", "capture", "device", "digital", "interface",
                 "hd", "input", "the", "and", "microphone", "camera"}
# Names that usually mean "this is a capture card", used to pick a default device.
CARD_HINTS = ["capture", "elgato", "avermedia", "cam link", "hdmi", "usb video",
              "game", "live gamer", "razer ripsaw", "magewell", "genki"]
# Fake webcams that streaming apps make (OBS, Streamlabs, XSplit...). A capture card can only be
# opened by one app at a time, so while streaming Cliptoon records the stream app's virtual camera.
VIRTUAL_CAM_HINTS = ["virtual cam", "virtual webcam", "obs-camera", "vcam"]


def isVirtualCam(name: str | None) -> bool:
    return bool(name) and any(h in name.lower() for h in VIRTUAL_CAM_HINTS)


def pickVirtualCam(videos: list[str]) -> str | None:
    """The streaming app's virtual camera, preferring OBS's."""
    cams = [v for v in videos if isVirtualCam(v)]
    return next((v for v in cams if "obs" in v.lower()), cams[0] if cams else None)


def listDevices(ffmpeg: str) -> tuple[list[str], list[str]]:
    """Return (videoDevices, audioDevices)."""
    if sys.platform == "win32":
        return _listDshow(ffmpeg)
    if sys.platform.startswith("linux"):
        return sorted(glob.glob("/dev/video*")), []
    return [], []


def _listDshow(ffmpeg: str) -> tuple[list[str], list[str]]:
    cmd = [ffmpeg, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"]
    out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", **NO_STDIN).stderr
    videos, audios, section = [], [], None
    for line in out.splitlines():
        if "Alternative name" in line:
            continue
        # Older FFmpeg prints section headers instead of a "(video)" tag per line.
        if "DirectShow video devices" in line:
            section = "video"
        elif "DirectShow audio devices" in line:
            section = "audio"
        m = re.search(r'"(.+?)"(?:\s+\((video|audio|none)\))?', line)
        if not m:
            continue
        kind = m.group(2) or section
        if kind == "video":
            videos.append(m.group(1))
        elif kind == "audio":
            audios.append(m.group(1))
    return videos, audios


def pickVideo(videos: list[str]) -> str | None:
    """Prefer something that looks like a capture card, else the first real device."""
    real = [v for v in videos if not isVirtualCam(v)]
    for v in real:
        if any(h in v.lower() for h in CARD_HINTS):
            return v
    return (real or videos or [None])[0]


def pickAudioFor(video: str, audios: list[str]) -> str | None:
    """Capture cards usually have an audio device with a similar name. Find it."""
    if isVirtualCam(video):
        # Virtual cams have no sound, so use whatever looks like the capture card's audio.
        return next((a for a in audios if any(h in a.lower() for h in CARD_HINTS)), None)
    words = {w for w in re.findall(r"[a-z0-9]+", video.lower()) if w not in GENERIC_WORDS and len(w) > 1}
    best, bestScore = None, 0
    for a in audios:
        score = len(words & set(re.findall(r"[a-z0-9]+", a.lower())))
        if score > bestScore:
            best, bestScore = a, score
    return best


def inputArgs(source: str, audio: str | None, size: str | None, fps: int | None) -> list[str]:
    """FFmpeg args to read from the source. size/fps None = let the device decide."""
    if source == TEST_SOURCE:
        s, r = size or "1920x1080", fps or 60
        return ["-re", "-f", "lavfi", "-i", f"testsrc2=size={s}:rate={r}",
                "-re", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000"]

    fmt = []
    if size:
        fmt += ["-video_size", size]
    if fps:
        fmt += ["-framerate", str(fps)]

    if sys.platform == "win32":
        spec = f"video={source}" + (f":audio={audio}" if audio else "")
        return ["-f", "dshow", "-rtbufsize", "512M", *fmt, "-i", spec]
    if sys.platform.startswith("linux"):
        return ["-f", "v4l2", *fmt, "-i", source]
    raise RuntimeError(f"Platform {sys.platform} isn't supported yet.")
