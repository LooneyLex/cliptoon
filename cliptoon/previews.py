"""Thumbnails and hover previews for the recent clips list.

For each clip FFmpeg makes a small JPEG thumbnail and a low-res preview: the clip at
256px wide / 15 fps, saved as back-to-back JPEG frames in one .mjpeg file, so the window
can flip through them with no video player needed. Both are cached (keyed by the clip's
path, size and modified time) so each clip is only processed once.

All FFmpeg work runs on one background thread at low priority, so it doesn't slow
down recording or the window.
"""

import hashlib
import os
import subprocess
import sys
import threading
from pathlib import Path

from . import settings
from .ffmpegTools import NO_STDIN

THUMB_WIDTH = 320
PREVIEW_WIDTH = 256
PREVIEW_FPS = 15
PREVIEW_MAX_SECONDS = 60   # long clips preview their first minute

if sys.platform == "win32":
    LOW_PRIORITY = {**NO_STDIN, "creationflags": NO_STDIN.get("creationflags", 0)
                    | subprocess.BELOW_NORMAL_PRIORITY_CLASS}
else:
    LOW_PRIORITY = {**NO_STDIN, "preexec_fn": lambda: os.nice(10)}


def cacheDir() -> Path:
    return settings.settingsPath().parent / "previews"


def cacheKey(clip: Path) -> str:
    st = clip.stat()
    return hashlib.sha1(f"{clip.resolve()}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:20]


def thumbPath(clip: Path) -> Path:
    return cacheDir() / f"{cacheKey(clip)}.jpg"


def previewPath(clip: Path) -> Path:
    return cacheDir() / f"{cacheKey(clip)}.mjpeg"


def _run(ffmpeg: str, args: list[str], out: Path, procs: list) -> bool:
    """Run FFmpeg writing to a temp file, then move it into place (so a half-written
    file is never picked up). Returns True if it worked."""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-threads", "2", *args,
           "-f", "mjpeg", str(tmp)]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **LOW_PRIORITY)
        procs.append(proc)
        try:
            ok = proc.wait(timeout=300) == 0
        finally:
            procs.remove(proc)
        if ok and tmp.exists() and tmp.stat().st_size > 0:
            os.replace(tmp, out)
            return True
    except Exception:
        pass
    tmp.unlink(missing_ok=True)
    return False


def makeThumb(ffmpeg: str, clip: Path, procs: list | None = None) -> Path | None:
    out = thumbPath(clip)
    if out.exists():
        return out
    procs = [] if procs is None else procs
    frame = ["-frames:v", "1", "-vf", f"scale={THUMB_WIDTH}:-2", "-q:v", "3"]
    # 1s in skips any black first frame; very short clips fall back to the start.
    if _run(ffmpeg, ["-ss", "1", "-i", str(clip), *frame], out, procs) or \
            _run(ffmpeg, ["-i", str(clip), *frame], out, procs):
        return out
    return None


def makePreview(ffmpeg: str, clip: Path, procs: list | None = None) -> Path | None:
    out = previewPath(clip)
    if out.exists():
        return out
    procs = [] if procs is None else procs
    args = ["-i", str(clip), "-t", str(PREVIEW_MAX_SECONDS), "-an",
            "-vf", f"fps={PREVIEW_FPS},scale={PREVIEW_WIDTH}:-2", "-q:v", "6"]
    return out if _run(ffmpeg, args, out, procs) else None


def splitJpegs(data: bytes) -> list[bytes]:
    """Split back-to-back JPEGs (FFmpeg's mjpeg output) into single frames."""
    frames, pos, n = [], 0, len(data)
    while True:
        start = data.find(b"\xff\xd8", pos)
        if start < 0:
            return frames
        i = start + 2
        # Header segments (each has a length) up to the start of the image data.
        while i + 4 <= n and data[i] == 0xFF:
            marker = data[i + 1]
            i += 2 + int.from_bytes(data[i + 2:i + 4], "big")
            if marker == 0xDA:
                break
        # Image data ends at the first 0xFF that isn't padding (FF 00) or a restart marker.
        while True:
            i = data.find(b"\xff", i)
            if i < 0 or i + 1 >= n:
                return frames
            if data[i + 1] == 0x00 or 0xD0 <= data[i + 1] <= 0xD7:
                i += 2
                continue
            break
        if data[i + 1] == 0xD9:
            frames.append(data[start:i + 2])
            pos = i + 2
        else:
            pos = i  # something odd: look for the next frame from here


def loadFrames(path: Path) -> list[bytes]:
    try:
        return splitJpegs(path.read_bytes())
    except OSError:
        return []


class PreviewMaker:
    """Makes thumbnails and previews on a background thread.

    onThumb(clipPath, thumbPath) fires when a thumbnail is ready.
    onFrames(clipPath, frames) fires after wantFrames(), with the preview's JPEG frames
    (empty list if it couldn't be made). Both are called from the background thread.
    """

    def __init__(self, ffmpeg: str, onThumb, onFrames):
        self.ffmpeg = ffmpeg
        self.onThumb = onThumb
        self.onFrames = onFrames
        self.jobs: list[tuple] = []   # ("thumb" | "preview" | "frames", clip) or ("prune", clips)
        self.failed: set[tuple[str, str]] = set()  # (kind, cache key): don't keep retrying broken clips
        self.cond = threading.Condition()
        self.procs: list = []
        self.stopped = False
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def setClips(self, clips: list[Path]):
        """Queue thumbnails for all clips (first, they're quick), then previews, newest first.
        Also clears out cached files for clips that aren't in the list anymore."""
        with self.cond:
            self.jobs = [j for j in self.jobs if j[0] == "frames"]
            self.jobs += [("prune", list(clips))]
            self.jobs += [("thumb", c) for c in clips] + [("preview", c) for c in clips]
            self.cond.notify()

    def wantFrames(self, clip: Path):
        """The mouse is resting on this clip: get its preview frames to onFrames ASAP."""
        try:
            ready = previewPath(clip).exists()
        except OSError:
            return  # clip deleted
        if ready:
            threading.Thread(target=lambda: self.onFrames(str(clip), loadFrames(previewPath(clip))),
                             daemon=True).start()
            return
        with self.cond:
            self.jobs = [j for j in self.jobs if j[0] != "frames"]  # only the latest hover matters
            self.jobs.insert(0, ("frames", clip))
            self.cond.notify()

    def stop(self):
        with self.cond:
            self.stopped = True
            self.jobs = []
            self.cond.notify()
        for proc in list(self.procs):
            try:
                proc.kill()
            except Exception:
                pass

    def _loop(self):
        while True:
            with self.cond:
                while not self.jobs and not self.stopped:
                    self.cond.wait()
                if self.stopped:
                    return
                kind, clip = self.jobs.pop(0)
            try:
                self._do(kind, clip)
            except Exception:
                pass  # clip deleted mid-way etc.; just skip it

    def _do(self, kind: str, clip):
        if kind == "prune":  # done on this thread so it can't race with files being made
            return self._prune(clip)
        if not clip.exists():
            return
        key = cacheKey(clip)
        if kind == "thumb":
            if ("thumb", key) not in self.failed:
                out = makeThumb(self.ffmpeg, clip, self.procs)
                if out:
                    self.onThumb(str(clip), str(out))
                else:
                    self.failed.add(("thumb", key))
            return
        out = None
        if ("preview", key) not in self.failed:
            out = makePreview(self.ffmpeg, clip, self.procs)
            if not out and not self.stopped:
                self.failed.add(("preview", key))
        if kind == "frames":
            self.onFrames(str(clip), loadFrames(out) if out else [])

    def _prune(self, clips: list[Path]):
        keep = set()
        for c in clips:
            try:
                keep.add(cacheKey(c))
            except OSError:
                pass
        folder = cacheDir()
        if not folder.exists():
            return
        for f in folder.iterdir():
            if f.suffix in (".jpg", ".mjpeg", ".tmp") and f.name.split(".")[0] not in keep:
                try:
                    f.unlink()
                except OSError:
                    pass  # in use right now; next time
