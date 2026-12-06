"""Keeps the clip folder under a size limit by deleting the oldest clips first.

Only Cliptoon's own files count and can be deleted: "Cliptoon 2026-11-29 001.mp4" and its
"... discord.mp4" / "... twitter.mp4" copies, right in the clip folder (not subfolders).
Anything else in the folder (your own videos, renamed clips) is never touched.
The newest clip is always kept, even if it's bigger than the limit on its own.
"""

import re
from pathlib import Path

GB = 1024 ** 3  # the "GB" Windows Explorer shows
MAX_GB = 10000

CLIP_NAME = re.compile(r"^Cliptoon (\d{4}-\d{2}-\d{2}) (\d{3,})(?: (?:discord|twitter))?\.mp4$",
                       re.IGNORECASE)


def ownClips(folder: Path) -> list[tuple[Path, int]]:
    """Cliptoon's clips in the folder as (path, bytes), oldest first.
    Ordered by the date + number in the name, so a compressed copy goes with its clip."""
    clips = []
    try:
        entries = list(Path(folder).iterdir())
    except OSError:
        return []
    for f in entries:
        m = CLIP_NAME.match(f.name)
        if not m:
            continue
        try:
            if not f.is_file() or f.is_symlink():
                continue
            st = f.stat()
        except OSError:
            continue
        clips.append(((m.group(1), int(m.group(2)), st.st_mtime), f, st.st_size))
    clips.sort(key=lambda c: c[0])
    return [(f, size) for _, f, size in clips]


def folderSize(folder: Path) -> int:
    return sum(size for _, size in ownClips(folder))


def clipKey(path) -> tuple | None:
    """("2026-11-29", "001") for a clip and its discord/twitter copies, None for other files."""
    m = CLIP_NAME.match(Path(path).name)
    return m.group(1, 2) if m else None


def toDelete(folder: Path, limitGb: float, keep=()) -> list[tuple[Path, int]]:
    """Which clips would have to go to get under the limit (oldest first). 0 = no limit.
    `keep` = clips that must stay, with their copies (e.g. one being compressed right now)."""
    if not limitGb or limitGb <= 0:
        return []
    clips = ownClips(folder)
    if not clips:
        return []
    limit = limitGb * GB
    total = sum(size for _, size in clips)
    # The newest clip and any copies made from it always stay.
    keepKeys = {clipKey(k) for k in keep} | {clipKey(clips[-1][0])}
    out = []
    for f, size in clips:
        if total <= limit:
            break
        if clipKey(f) in keepKeys:
            continue
        out.append((f, size))
        total -= size
    return out


def enforce(folder: Path, limitGb: float, keep=()) -> tuple[int, int]:
    """Delete the oldest clips until the folder is under the limit.
    Returns (clips deleted, bytes freed). Clips open in another app are skipped."""
    count = freed = 0
    for f, size in toDelete(folder, limitGb, keep):
        try:
            f.unlink()
        except OSError:
            continue  # e.g. playing in a video player right now; try again next time
        count += 1
        freed += size
    return count, freed


def describe(count: int, freed: int) -> str:
    return f"Deleted {count} old clip{'s' if count != 1 else ''} ({freed / GB:.1f} GB) to stay under the folder limit"
