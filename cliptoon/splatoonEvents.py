"""Spots Splatoon events (splats, getting splatted, specials, wins) in the frame feed.

The HUD always draws these in the same places, so the plan is to compare small
fixed regions of each frame against reference images cut from real footage.
Those reference images don't exist yet (need real Switch 2 capture card footage),
so for now this detects nothing and `ready()` says so.
"""

from .autoClip import FRAME_H, FRAME_W


class SplatoonDetector:
    def __init__(self, width: int = FRAME_W, height: int = FRAME_H):
        self.width, self.height = width, height

    @staticmethod
    def ready() -> bool:
        """False until the HUD reference images are in."""
        return False

    def feed(self, frame: bytes) -> set[str]:
        return set()
