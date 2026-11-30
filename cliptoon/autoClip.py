"""Auto-clip: save a clip by itself when something happens in the match.

FFmpeg sends a small, low-fps copy of the picture alongside the recording (it
doesn't touch clip quality). A detector looks at fixed spots on the Splatoon HUD
for each frame and reports events; this file turns those into clip saves.
"""

import math
import threading
import time

# The copy of the picture the detector sees. Raw BGR bytes, FRAME_W x FRAME_H.
FRAME_W, FRAME_H, FRAME_FPS = 960, 540, 5
FRAME_BYTES = FRAME_W * FRAME_H * 3

# Things you can auto-clip on, in the order they show in the app.
EVENTS = {
    "splat": "I splat someone",
    "death": "I get splatted",
    "special": "I use a special",
    "win": "We win a match",
}


class AutoClipper:
    """Turns detector events into clip saves. Waits a few seconds after the event so
    the clip shows what happens next, and has a cooldown so one fight isn't five clips
    (events during the wait just ride along in the same clip)."""

    def __init__(self, detector, onTrigger, afterSeconds: float = 4.0, cooldownSeconds: float = 15.0):
        self.detector = detector              # has .feed(frame) -> set of event names
        self.onTrigger = onTrigger            # called with the event name, from a background thread
        self.afterSeconds = afterSeconds
        self.cooldownSeconds = cooldownSeconds
        self.enabled = False
        self.wanted: set[str] = set(EVENTS)
        self.lastTrigger = -math.inf
        self.lock = threading.Lock()

    def onFrame(self, frame: bytes):
        """Called for every frame. The detector keeps running while auto-clip is off,
        so it's already up to speed the moment you switch it on."""
        events = self.detector.feed(frame)
        hits = events & self.wanted if self.enabled else set()
        if not hits:
            return
        now = time.monotonic()
        with self.lock:
            if now - self.lastTrigger < self.cooldownSeconds:
                return
            self.lastTrigger = now
        event = next(e for e in EVENTS if e in hits)
        timer = threading.Timer(self.afterSeconds, lambda: self.enabled and self.onTrigger(event))
        timer.daemon = True
        timer.start()
