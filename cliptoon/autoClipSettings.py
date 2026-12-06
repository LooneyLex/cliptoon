"""The "Auto-clip settings" window: pick which events save a clip, how long each clip is,
and the splat streak (only clip once X splats land within the clip)."""

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout,
                               QLabel, QSpinBox, QVBoxLayout)

from .autoClip import AFTER_SECONDS, EVENTS, MAX_LENGTH, MAX_STREAK, MIN_LENGTH, cleanEventSettings


class AutoClipSettings(QDialog):
    def __init__(self, parent, events: dict, splatStreak: int):
        super().__init__(parent)
        self.setWindowTitle("Auto-clip settings")
        events = cleanEventSettings(events)

        grid = QGridLayout()
        grid.addWidget(QLabel("<b>Clip when...</b>"), 0, 0)
        grid.addWidget(QLabel("<b>Clip length</b>"), 0, 1)
        self.boxes, self.lengths = {}, {}
        row = 1
        for event, label in EVENTS.items():
            box = QCheckBox(label)
            box.setChecked(events[event]["on"])
            length = QSpinBox()
            length.setRange(MIN_LENGTH, MAX_LENGTH)
            length.setSuffix(" seconds")
            length.setValue(events[event]["seconds"])
            length.setToolTip(f"How much before it happens. The clip also keeps about "
                              f"{AFTER_SECONDS:.0f} seconds after it.")
            box.toggled.connect(length.setEnabled)
            length.setEnabled(box.isChecked())
            grid.addWidget(box, row, 0)
            grid.addWidget(length, row, 1)
            self.boxes[event], self.lengths[event] = box, length
            row += 1

            if event == "splat":
                # Splat streak sits right under "I splat someone".
                self.streak = QSpinBox()
                self.streak.setRange(1, MAX_STREAK)
                self.streak.setValue(splatStreak)
                self.streak.setSuffix(" splats")
                self.streak.setSpecialValueText("Off (every splat)")
                self.streak.setToolTip("Only clip when this many of your splats happen within "
                                       "the splat clip length. 2 = doubles, 3 = triples, and so on.")
                streakRow = QHBoxLayout()
                streakRow.addSpacing(24)
                streakRow.addWidget(QLabel("Splat streak:"))
                streakRow.addWidget(self.streak, 1)
                box.toggled.connect(self.streak.setEnabled)
                self.streak.setEnabled(box.isChecked())
                grid.addLayout(streakRow, row, 0, 1, 2)
                row += 1

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(grid)
        layout.addWidget(buttons)

    def values(self) -> tuple[dict, int]:
        events = {e: {"on": self.boxes[e].isChecked(), "seconds": self.lengths[e].value()} for e in EVENTS}
        return events, self.streak.value()
