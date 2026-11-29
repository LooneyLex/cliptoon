"""Shrink a clip so it fits under Discord's upload limit, or make a Twitter copy.

Discord: works out the bitrate that fits the size, lowers resolution/fps if that
bitrate is too small for 1080p60 to look decent, encodes on the GPU, and retries
a bit smaller if the result still comes out too big.

Twitter: fixed 1080p60 H.264/AAC at ~10 Mbps (Twitter re-encodes anyway, so more is wasted),
trimmed to the last 2:20 if longer, since that's the free-account limit.
"""

import re
import subprocess
from pathlib import Path

from .ffmpegTools import NO_STDIN, encoderArgs

# Discord upload limits in MB (checked Nov 2026: free went 10 -> 20 MB in Aug 2026).
DISCORD_LIMITS = {
    "free": ("Free", 20),
    "basic": ("Nitro Basic", 50),
    "nitro": ("Nitro", 500),
}

SAFETY = 0.92        # aim a bit under the limit (container overhead, MB vs MiB)
MIN_KBPS = 250       # below this a clip is mush; tell the user to trim instead
MAX_TRIES = 3

# Twitter (free accounts, checked Nov 2026): 2:20 max, 512 MB max.
TWITTER_MAX_SECONDS = 140
TWITTER_MAX_MB = 512
TWITTER_VIDEO_KBPS = 10000
TWITTER_AUDIO_KBPS = 160


def limitLabel(tier: str) -> str:
    name, mb = DISCORD_LIMITS.get(tier, DISCORD_LIMITS["free"])
    return f"{name} ({mb} MB)"


def probe(ffmpeg: str, path: Path) -> dict:
    """Duration (s), width, height, fps and whether there's audio, read from FFmpeg's output."""
    out = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)],
                         capture_output=True, encoding="utf-8", errors="replace", **NO_STDIN).stderr
    info = {"duration": 0.0, "width": 0, "height": 0, "fps": 60.0, "audio": "Audio:" in out}
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if m:
        info["duration"] = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    m = re.search(r"Video:.*?, (\d{2,5})x(\d{2,5})", out)
    if m:
        info["width"], info["height"] = int(m[1]), int(m[2])
    m = re.search(r"([\d.]+) fps", out)
    if m:
        info["fps"] = float(m[1])
    return info


def pickShape(kbps: int, height: int, fps: float) -> tuple[int, int]:
    """Lower resolution/fps when the bitrate can't carry more. Returns (height, fps)."""
    if kbps >= 20000:
        h = min(height, 2160)
    elif kbps >= 3500:
        h = min(height, 1080)
    elif kbps >= 1500:
        h = min(height, 720)
    else:
        h = min(height, 480)
    f = fps if kbps >= 1000 else min(fps, 30)
    return h, round(f)


def outputPath(src: Path, suffix: str = "discord") -> Path:
    return src.with_name(f"{src.stem} {suffix}.mp4")


def compressClip(ffmpeg: str, encoder: str, src: Path, tier: str, onProgress=None) -> tuple[Path, str]:
    """Make a Discord-sized copy next to the clip. Returns (path, short description).
    onProgress(fraction 0..1) is called while encoding."""
    src = Path(src)
    limitMb = DISCORD_LIMITS.get(tier, DISCORD_LIMITS["free"])[1]
    limitBytes = limitMb * 1_000_000

    if src.stat().st_size <= limitBytes * SAFETY:
        return src, f"already under {limitMb} MB, no need to compress"

    info = probe(ffmpeg, src)
    if info["duration"] <= 0:
        raise RuntimeError("Couldn't read the clip's length.")

    audioKbps = 128 if info["audio"] else 0
    totalKbps = limitBytes * 8 * SAFETY / 1000 / info["duration"]
    videoKbps = int(totalKbps - audioKbps)
    if videoKbps < MIN_KBPS:
        raise RuntimeError(f"Too long to fit in {limitMb} MB and still look OK. "
                           f"Trim it or pick a bigger Discord size.")

    out = outputPath(src)
    for attempt in range(MAX_TRIES):
        height, fps = pickShape(videoKbps, info["height"] or 1080, info["fps"])
        _encode(ffmpeg, encoder, src, out, videoKbps, audioKbps, height, fps,
                info["duration"], onProgress)
        size = out.stat().st_size
        if size <= limitBytes:
            return out, f"{size / 1e6:.1f} MB, {height}p{fps}"
        videoKbps = int(videoKbps * limitBytes / size * 0.95)  # came out big; aim lower
        if videoKbps < MIN_KBPS:
            break
    out.unlink(missing_ok=True)
    raise RuntimeError(f"Couldn't get it under {limitMb} MB. Try trimming the clip.")


def compressForTwitter(ffmpeg: str, encoder: str, src: Path, onProgress=None) -> tuple[Path, str]:
    """Make a Twitter-ready copy next to the clip. Returns (path, short description)."""
    src = Path(src)
    info = probe(ffmpeg, src)
    if info["duration"] <= 0:
        raise RuntimeError("Couldn't read the clip's length.")

    # Too long for Twitter: keep the end, that's where the play you clipped is.
    start = max(0.0, info["duration"] - TWITTER_MAX_SECONDS)
    duration = info["duration"] - start
    height = min(info["height"] or 1080, 1080)
    fps = min(round(info["fps"]), 60)
    audioKbps = TWITTER_AUDIO_KBPS if info["audio"] else 0

    out = outputPath(src, "twitter")
    _encode(ffmpeg, encoder, src, out, TWITTER_VIDEO_KBPS, audioKbps, height, fps, duration,
            onProgress, start=start, maxFactor=1.5)
    size = out.stat().st_size
    if size > TWITTER_MAX_MB * 1_000_000:  # shouldn't happen at 10 Mbps for 2:20 (~180 MB)
        out.unlink(missing_ok=True)
        raise RuntimeError(f"Came out over {TWITTER_MAX_MB} MB. Try trimming the clip.")
    desc = f"{size / 1e6:.1f} MB, {height}p{fps}"
    if start:
        desc += f", trimmed to the last {TWITTER_MAX_SECONDS // 60}:{TWITTER_MAX_SECONDS % 60:02d} (Twitter's limit)"
    return out, desc


def _encode(ffmpeg, encoder, src, out, videoKbps, audioKbps, height, fps, duration, onProgress,
            start: float = 0.0, maxFactor: float = 1.2):
    # Tight peaks (maxFactor 1.2) by default so the size lands close to the target.
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           *(["-ss", f"{start:.3f}"] if start else []), "-i", str(src),
           "-vf", f"scale=-2:{height},fps={fps}",
           *encoderArgs(encoder, videoKbps, maxFactor=maxFactor),
           *(["-c:a", "aac", "-b:a", f"{audioKbps}k"] if audioKbps else ["-an"]),
           "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", str(out)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            encoding="utf-8", errors="replace", **NO_STDIN)
    for line in proc.stdout:
        if onProgress and line.startswith(("out_time_us=", "out_time_ms=")):  # both are microseconds
            try:
                onProgress(min(1.0, int(line.split("=")[1]) / 1e6 / duration))
            except ValueError:
                pass  # "N/A" at the very start
    err = proc.stderr.read()
    if proc.wait() != 0:
        raise RuntimeError(f"Compressing failed:\n{err[-800:]}")
