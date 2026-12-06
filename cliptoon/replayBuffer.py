"""Always-on recording that keeps the last N seconds, ready to save as a clip.

FFmpeg writes short .ts segments to a temp folder. Old segments get deleted.
Saving a clip = stitch the newest segments together with no re-encode (instant).
"""

import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from .autoClip import FRAME_BYTES, FRAME_FPS, FRAME_H, FRAME_W
from .ffmpegTools import HIDDEN, NO_STDIN, encoderArgs


def nextClipPath(clipDir: Path, day: datetime | None = None) -> Path:
    """Next free name for today, like "Cliptoon 2026-11-29 001.mp4".
    Numbers start at 1 each day and are worked out from the files already in the
    folder, so they carry on after a restart and never overwrite a clip."""
    date = f"{(day or datetime.now()):%Y-%m-%d}"
    pattern = re.compile(rf"cliptoon {date} (\d+)\b", re.IGNORECASE)
    used = [int(m.group(1)) for f in Path(clipDir).glob("*") if (m := pattern.match(f.name))]
    n = max(used, default=0) + 1
    return Path(clipDir) / f"Cliptoon {date} {n:03d}.mp4"


class ReplayBuffer:
    def __init__(self, ffmpeg: str, inArgs: list[str], hasAudio: bool, encoder: str,
                 bitrateMbps: int, fps: int, seconds: int, bufferDir: Path, clipDir: Path,
                 segSeconds: int = 2, liveArgs: list[str] | None = None):
        self.ffmpeg = ffmpeg
        self.inArgs = inArgs
        self.hasAudio = hasAudio
        self.encoder = encoder
        self.bitrateMbps = bitrateMbps
        self.fps = fps
        self.seconds = seconds
        self.bufferDir = Path(bufferDir)
        self.clipDir = Path(clipDir)
        self.segSeconds = segSeconds
        self.liveArgs = liveArgs or []  # extra FFmpeg outputs for the game window (see liveFeed)
        self.keep = -(-seconds // segSeconds)  # segments needed for a full clip (ceil)
        self.retain = self.keep  # segments kept around (more if auto clips can be longer)
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.stopEvent = threading.Event()
        self.logPath = self.bufferDir / "ffmpeg.log"
        # Called with each small frame (raw BGR bytes, see autoClip.FRAME_*) for auto-clip.
        self.onFrame = None

    # ---- recording ----

    def start(self):
        self.bufferDir.mkdir(parents=True, exist_ok=True)
        for old in self.bufferDir.glob("*.ts"):  # leftovers from a previous run
            old.unlink(missing_ok=True)
        self.clipDir.mkdir(parents=True, exist_ok=True)

        audioArgs = ["-c:a", "aac", "-b:a", "192k"] if self.hasAudio else ["-an"]
        cmd = [
            self.ffmpeg, "-hide_banner", "-y", *self.inArgs,
            *self.liveArgs,
            *encoderArgs(self.encoder, self.bitrateMbps * 1000),
            # A keyframe at every segment boundary so segments can be cut cleanly.
            "-g", str(self.fps * self.segSeconds),
            "-force_key_frames", f"expr:gte(t,n_forced*{self.segSeconds})",
            *audioArgs,
            # time_delta: B-frames (CPU encoder) shift timestamps a hair, which made the
            # first cut miss and the first chunk come out double length.
            "-f", "segment", "-segment_time", str(self.segSeconds), "-segment_time_delta", "0.05",
            "-segment_format", "mpegts", "-reset_timestamps", "1",
            str(self.bufferDir / "seg%06d.ts"),
            # Second output: a small, low-fps copy of the picture for auto-clip to look at.
            "-map", "0:v", "-vf", f"fps={FRAME_FPS},scale={FRAME_W}:{FRAME_H}",
            "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1",
        ]
        self.log = open(self.logPath, "w")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=self.log, **HIDDEN)
        self.stopEvent.clear()
        threading.Thread(target=self._cleanupLoop, daemon=True).start()
        threading.Thread(target=self._frameLoop, args=(self.proc.stdout,), daemon=True).start()

    def setSeconds(self, seconds: int):
        """Change clip length on the fly. Going longer fills up as recording continues."""
        self.seconds = seconds
        self.keep = -(-seconds // self.segSeconds)

    def setRetainSeconds(self, seconds: int):
        """Keep at least this much recorded, for auto clips longer than the normal length."""
        self.retain = -(-seconds // self.segSeconds)

    def isRunning(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def waitUntilRecording(self, timeout: float = 5) -> bool:
        """True once FFmpeg writes its first segment, False if it dies first."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not self.isRunning():
                return False
            if self._segments():
                return True
            time.sleep(0.1)
        return self.isRunning()

    def stop(self):
        self.stopEvent.set()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.stdin.write(b"q")  # ask FFmpeg to quit nicely
                self.proc.stdin.flush()
                self.proc.wait(timeout=10)
            except Exception:
                self.proc.kill()
        if getattr(self, "log", None):
            self.log.close()
        shutil.rmtree(self.bufferDir, ignore_errors=True)  # temp chunks are useless now

    def lastLog(self, lines: int = 15) -> str:
        try:
            return "\n".join(self.logPath.read_text(errors="replace").splitlines()[-lines:])
        except OSError:
            return ""

    def _frameLoop(self, pipe):
        """Always drain the frame pipe, even with auto-clip off (FFmpeg stalls otherwise).
        The detector runs on its own thread and skips frames if it falls behind,
        so a slow detector can never hold up the recording."""
        latest = {"frame": None, "done": False}
        ready = threading.Event()

        def detect():
            while ready.wait() and not latest["done"]:
                ready.clear()
                frame, latest["frame"] = latest["frame"], None
                callback = self.onFrame
                if frame and callback:
                    try:
                        callback(frame)
                    except Exception:
                        pass  # a broken detector must never kill recording

        threading.Thread(target=detect, daemon=True).start()
        while True:
            frame = pipe.read(FRAME_BYTES)
            if len(frame) < FRAME_BYTES:
                break  # FFmpeg stopped
            latest["frame"] = frame
            ready.set()
        latest["done"] = True
        ready.set()

    # ---- segments ----

    def _segments(self) -> list[Path]:
        return sorted(self.bufferDir.glob("seg*.ts"))

    def _cleanupLoop(self):
        while not self.stopEvent.wait(1):
            with self.lock:
                for old in self._segments()[:-(max(self.keep, self.retain) + 2)]:
                    old.unlink(missing_ok=True)

    # ---- clips ----

    def saveClip(self, seconds: int | None = None) -> Path:
        """Save the last `seconds` (default: the clip length setting) as an .mp4 and return its path."""
        # Wait for the segment being written right now to finish,
        # so the moment you pressed the key is in the clip.
        current = self._segments()
        newest = current[-1] if current else None
        deadline = time.time() + self.segSeconds * 3 + 1
        while time.time() < deadline:
            segs = self._segments()
            if segs and (newest is None or segs[-1] > newest) and len(segs) >= 2:
                break
            time.sleep(0.1)

        with self.lock:
            done = self._segments()[:-1]  # last one is still being written
            if not done:
                raise RuntimeError("Nothing recorded yet.")
            count = -(-seconds // self.segSeconds) if seconds else self.keep  # ceil
            parts = done[-count:]
            listFile = self.bufferDir / "concat.txt"
            listFile.write_text("".join(f"file '{p.as_posix()}'\n" for p in parts))
            out = nextClipPath(self.clipDir)
            cmd = [self.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                   "-f", "concat", "-safe", "0", "-i", str(listFile),
                   "-c", "copy", "-movflags", "+faststart", str(out)]
            result = subprocess.run(cmd, capture_output=True, text=True, **NO_STDIN)
        if result.returncode != 0:
            raise RuntimeError(f"Saving clip failed:\n{result.stderr}")
        return out
