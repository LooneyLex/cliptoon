"""Spots Splatoon 3 events in the auto-clip frame feed (960x540 BGR, 5 fps).

The HUD always draws things in the same places, so each check just looks at one
small fixed spot. Spots and thresholds were measured on Lex's real Switch 2 footage
(1080p60 capture, Dec 2026). Only in-match stuff: no lobby or results screens.

- splat:   a new "Splatted <name>!" banner at the bottom (matched on its skull icon,
           new = the bottom banner's text changed)
- death:   "Respawn in" shows bottom right (killcam and map screen)
- wipeout: all 4 enemy icons at the top are crossed out (grey X) while the HUD is up
- special: the special gauge was full (white "Press R" ring) and turns back to a
           draining orange ring without you dying
"""

from pathlib import Path

import numpy as np

from .autoClip import FRAME_FPS, FRAME_H, FRAME_W

REF = Path(__file__).resolve().parent / "hudRefs"

# Bottom "Splatted ..." banner (newest one is always the bottom slot).
SKULL_BOX = (499, 519, 360, 378)          # y0, y1, x0, x1 of the skull icon
BANNER_TEXT = (502, 516, 385, 600)
BANNER_STEP = 33                          # older banners stack upward this many px apart
# Top icons: centers of the 4 enemy icons (your team is always on the left).
ENEMY_X = (540, 590, 640, 690)
ALLY_X = (292, 334, 375, 416)
ICON_Y = (18, 46)
RESPAWN_BOX = (487, 507, 820, 862)
TIMER_BOX = (22, 48, 455, 505)            # match clock (dark box), gone on map/results screens
# Special gauge ring, top right.
RING_CENTER, RING_R = (895, 52), (27, 42)


def _saturated(bgr: np.ndarray) -> np.ndarray:
    """Pixels with real color (not grey/white/black), like HSV S > 110 and V > 90."""
    mx = bgr.max(axis=-1).astype(np.int16)
    mn = bgr.min(axis=-1).astype(np.int16)
    return (mx > 90) & ((mx - mn) * 255 > 110 * np.maximum(mx, 1))


def _shiftScore(gray, box, score, shift=2):
    """Best score of `score(patch)` with the box nudged up to `shift` px (capture cards
    crop a pixel or two differently)."""
    y0, y1, x0, x1 = box
    best = -1.0
    for dy in range(-shift, shift + 1):
        for dx in range(-shift, shift + 1):
            best = max(best, score(gray[y0 + dy:y1 + dy, x0 + dx:x1 + dx]))
    return best


class SplatoonDetector:
    def __init__(self, width: int = FRAME_W, height: int = FRAME_H):
        self.width, self.height = width, height
        skull = np.load(REF / "skull.npy").astype(np.float32)
        self.skull = (skull - skull.mean()) / skull.std()
        self.respawn = np.load(REF / "respawn.npy").astype(bool)
        yy, xx = np.mgrid[0:height, 0:width]
        r = np.hypot(xx - RING_CENTER[0], yy - RING_CENTER[1])
        self.ring = (r > RING_R[0]) & (r < RING_R[1]) & (xx > RING_CENTER[0] - 15)
        self.n = 0
        # splat banner
        self.lastText = None      # text of the newest banner we already counted
        self.prevText = None
        self.noBanner = 99
        self.gap = False
        # death
        self.lastDeath = -1e9
        # wipeout
        self.wiped, self.wipeFrames, self.unwipeFrames = False, 0, 0
        # special
        self.readyFrames, self.armed, self.candidate = 0, None, None

    @staticmethod
    def ready() -> bool:
        return (REF / "skull.npy").exists() and (REF / "respawn.npy").exists()

    # ---- the checks (each returns a number, so they're easy to tune on footage) ----

    def skullScore(self, gray) -> float:
        t = self.skull

        def ncc(p):
            s = p.std()
            return float(((p - p.mean()) / s * t).mean()) if s > 1 else -1.0
        return _shiftScore(gray, SKULL_BOX, ncc, 3)

    def respawnScore(self, gray) -> float:
        t = self.respawn

        def match(p):
            w = p > 170
            return (w & t).sum() / t.sum() - (w & ~t).sum() / (~t).sum()
        return _shiftScore(gray, RESPAWN_BOX, match)

    @staticmethod
    def iconsUp(bgr, xs) -> list[bool]:
        """True for each icon that is in color (alive), False when greyed out/crossed."""
        y0, y1 = ICON_Y
        return [_saturated(bgr[y0:y1, x - 14:x + 14]).mean() > 0.1 for x in xs]

    @staticmethod
    def iconsDown(bgr, xs) -> list[bool]:
        """True for each icon that's crossed out: no color, just dark + light grey."""
        y0, y1 = ICON_Y
        out = []
        for x in xs:
            p = bgr[y0:y1, x - 14:x + 14].astype(np.int16)
            mx, mn = p.max(-1), p.min(-1)
            grey = (mx - mn) < 35
            out.append(_saturated(p).mean() <= 0.1 and (grey & ((mx < 70) | (mx > 120))).mean() > 0.3)
        return out

    def ringState(self, bgr) -> tuple[float, float]:
        """(white, orange) share of the special ring. Full gauge = white, filling = orange."""
        p = bgr[self.ring].astype(np.int16)
        b, g, r = p[:, 0], p[:, 1], p[:, 2]
        mx, mn = p.max(1), p.min(1)
        white = ((mx > 190) & ((mx - mn) * 255 < 110 * mx)).mean()
        orange = ((r > 150) & (r - b > 110) & (g > 0.25 * r) & (g < 0.85 * r)).mean()
        return float(white), float(orange)

    # ---- per frame ----

    def feed(self, frame: bytes) -> set[str]:
        bgr = np.frombuffer(frame, np.uint8).reshape(self.height, self.width, 3)
        gray = bgr.astype(np.float32) @ np.float32([0.114, 0.587, 0.299])
        self.n += 1
        now = self.n / FRAME_FPS
        events = set()

        dead = self.respawnScore(gray) > 0.6
        if dead and now - self.lastDeath > 8:
            events.add("death")
        if dead:
            self.lastDeath = now
        recentlyDead = now - self.lastDeath < 3

        if self._newSplat(gray):
            events.add("splat")
        if self._wipeout(bgr, recentlyDead):
            events.add("wipeout")
        if self._special(bgr, now, recentlyDead):
            events.add("special")
        if self.n <= FRAME_FPS:
            return set()  # just started: a banner already on screen isn't a new splat
        return events

    def _newSplat(self, gray) -> bool:
        """A new splat = a new banner lands in the bottom slot: either nothing was showing,
        or the banner we counted last got pushed up one slot. (Just checking "the text
        changed" isn't enough: the map and other popups cover the banner text.)"""
        if self.skullScore(gray) < 0.85:
            self.noBanner += 1
            if self.noBanner >= 2:
                self.gap = True  # banner went away for a moment
            if self.noBanner > FRAME_FPS:  # gone for a second: next banner is new, even same name
                self.lastText = None
            self.prevText = None
            return False
        self.noBanner = 0
        text = _bannerText(gray, 0)
        steady = self.prevText is not None and _textDiff(text, self.prevText) < 0.25
        self.prevText = text
        if not steady:
            return False  # still sliding in, look again next frame
        gap, self.gap = self.gap, False
        if self.lastText is None:
            self.lastText = text
            return True
        if gap and _textDiff(text, self.lastText) >= 0.35:
            self.lastText = text  # old one faded, then a new one popped up
            return True
        if _textDiff(text, self.lastText) < 0.35:  # (gap: it flickered, still the same one)
            self.lastText = text  # same banner (follow it as it fades)
            return False
        if _textDiff(_bannerText(gray, 1), self.lastText) < 0.35:
            self.lastText = text  # last one moved up a slot: this one is new
            return True
        return False  # something is covering the banner

    def _wipeout(self, bgr, recentlyDead) -> bool:
        enemiesDown = all(self.iconsDown(bgr, ENEMY_X))
        y0, y1, x0, x1 = TIMER_BOX
        clock = (bgr[y0:y1, x0:x1].max(axis=-1) < 60).mean() > 0.4
        hudUp = clock and sum(self.iconsUp(bgr, ALLY_X)) >= 2  # map screen hides the icons
        if enemiesDown and hudUp and not recentlyDead:
            self.wipeFrames += 1
            self.unwipeFrames = 0
        else:
            self.wipeFrames = 0
            self.unwipeFrames += 1
            if self.unwipeFrames > 2 * FRAME_FPS:
                self.wiped = False
        if self.wipeFrames >= 2 and not self.wiped:
            self.wiped = True
            return True
        return False

    def _special(self, bgr, now, recentlyDead) -> bool:
        white, orange = self.ringState(bgr)
        if recentlyDead:
            self.readyFrames, self.armed, self.candidate = 0, None, None
            return False
        if white > 0.2 and orange < 0.02:  # a part-full ring always has some orange
            self.readyFrames += 1
            if self.readyFrames >= 3:
                self.armed = now  # gauge full, waiting for you to use it
            return False
        self.readyFrames = 0
        if self.armed is not None and now - self.armed > 1.0:
            self.armed = None  # wasn't really full (sky behind the ring, etc.)
        if self.armed is not None and orange > 0.2:
            # Full gauge went straight back to orange: you used it (or you're about to die, so wait).
            self.armed, self.candidate = None, now
        if self.candidate is not None and now - self.candidate >= 1.5:
            self.candidate = None
            return True
        return False


def _bannerText(gray, slot: int) -> np.ndarray:
    """White text pixels of the banner `slot` places up from the bottom one."""
    y0, y1, x0, x1 = BANNER_TEXT
    up = slot * BANNER_STEP
    return gray[y0 - up:y1 - up, x0:x1] > 170


def _textDiff(a: np.ndarray, b: np.ndarray) -> float:
    union = (a | b).sum()
    return float((a ^ b).sum() / union) if union else 0.0
