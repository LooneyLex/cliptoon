"""Auto-clip: save a clip by itself when something happens in the match.

FFmpeg sends a small, low-fps copy of the picture alongside the recording (it
doesn't touch clip quality). A detector looks at fixed spots on the Splatoon HUD
for each frame and reports events; this file turns those into clip saves.
"""

import threading
import time

# The copy of the picture the detector sees. Raw BGR bytes, FRAME_W x FRAME_H.
FRAME_W, FRAME_H, FRAME_FPS = 960, 540, 5
FRAME_BYTES = FRAME_W * FRAME_H * 3

# Things you can auto-clip on, in the order they show in the app.
EVENTS = {
    "splat": "I splat someone",
    "wipeout": "We wipe out the other team",
    "special": "I use a special",
    "death": "I get splatted",
    "win": "We win a match",
}
NAME_ORDER = ["wipeout", "win", "special", "splat", "death"]  # which names a clip with several
# Default on/off and clip length (seconds before the event) for each one.
EVENT_DEFAULTS = {
    "splat": {"on": True, "seconds": 15},
    "wipeout": {"on": True, "seconds": 30},
    "special": {"on": False, "seconds": 15},
    "death": {"on": False, "seconds": 15},
    "win": {"on": True, "seconds": 20},
}
# Splat streak: only clip once this many splats land within the splat clip's length.
MAX_STREAK = 10
AFTER_SECONDS = 4.0       # keep recording this long after the last event before saving
MAX_WAIT = 15.0           # but never wait longer than this after the first one
MIN_LENGTH, MAX_LENGTH = 5, 120


def cleanEventSettings(saved) -> dict:
    """Fill in missing events and fix bad values. Accepts the old list format too."""
    if isinstance(saved, list):  # early builds saved just the names that were on
        saved = {e: {"on": e in saved} for e in EVENTS}
    if not isinstance(saved, dict):
        saved = {}
    out = {}
    for event, default in EVENT_DEFAULTS.items():
        mine = saved.get(event) if isinstance(saved.get(event), dict) else {}
        try:
            secs = max(MIN_LENGTH, min(MAX_LENGTH, int(mine.get("seconds", default["seconds"]))))
        except (TypeError, ValueError):
            secs = default["seconds"]
        out[event] = {"on": bool(mine.get("on", default["on"])), "seconds": secs}
    return out


def describe(events, splats: int) -> str:
    """Status line text for an auto clip, e.g. "Triple splat" or "We win a match"."""
    if "splat" in events and splats >= 2 and "wipeout" not in events:
        return f"{splats}-splat streak"
    return EVENTS[next(e for e in NAME_ORDER if e in events)]  # the most exciting one names it


def cleanStreak(value) -> int:
    try:
        return max(1, min(MAX_STREAK, int(value)))
    except (TypeError, ValueError):
        return 1


class AutoClipper:
    """Turns detector events into clip saves.

    After an event it keeps recording a few seconds so the clip shows what happens next.
    More events in that time join the same clip (and push the save back a bit, up to
    MAX_WAIT), so a whole fight is one clip, not five. The clip covers the longest
    "seconds before" of the events in it, counted from the first one."""

    def __init__(self, detector, onTrigger):
        self.detector = detector      # has .feed(frame) -> set of event names
        self.onTrigger = onTrigger    # called with (description, seconds) from a background thread
        self.enabled = False
        self.events = cleanEventSettings(None)
        self.splatStreak = 1
        self.splatTimes: list[float] = []
        self.pending = None           # {"first", "last", "events": {name: seconds}} while waiting
        self.lock = threading.Lock()

    def configure(self, events: dict, splatStreak: int):
        self.events = cleanEventSettings(events)
        self.splatStreak = cleanStreak(splatStreak)

    def wants(self) -> bool:
        return any(e["on"] for e in self.events.values())

    def onFrame(self, frame: bytes):
        """Called for every frame. The detector keeps running while auto-clip is off,
        so it's already up to speed the moment you switch it on."""
        self.onEvents(self.detector.feed(frame), time.monotonic())

    def onEvents(self, events: set, now: float):
        hits, splats = {}, 0
        for event in events:
            if event == "splat":
                window = self.events["splat"]["seconds"]
                self.splatTimes = [t for t in self.splatTimes if now - t <= window] + [now]
                splats = len(self.splatTimes)
                if splats < self.splatStreak:
                    continue
            setting = self.events.get(event)
            if self.enabled and setting and setting["on"]:
                hits[event] = setting["seconds"]
        if not hits:
            return
        with self.lock:
            if self.pending:
                self.pending["last"] = now
                self.pending["splats"] = max(self.pending["splats"], splats)
                for event, secs in hits.items():
                    self.pending["events"].setdefault(event, secs)
                return
            self.pending = {"first": now, "last": now, "events": hits, "splats": splats}
        threading.Thread(target=self._waitThenSave, daemon=True).start()

    def _waitThenSave(self):
        while True:
            with self.lock:
                p = self.pending
                due = min(p["last"] + AFTER_SECONDS, p["first"] + MAX_WAIT)
            wait = due - time.monotonic()
            if wait <= 0:
                break
            time.sleep(min(wait, 0.25))
        with self.lock:
            p, self.pending = self.pending, None
        if not self.enabled:
            return
        # The clip ends now, so add the time since the first event to its "seconds before".
        seconds = max(p["events"].values()) + (time.monotonic() - p["first"])
        self.onTrigger(describe(p["events"], p["splats"]), round(seconds))

    @staticmethod
    def longestClip(events: dict) -> int:
        """Most seconds an auto clip can need, so the buffer keeps enough around."""
        events = cleanEventSettings(events)
        return max(e["seconds"] for e in events.values()) + int(MAX_WAIT) + 2
