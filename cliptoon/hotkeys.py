"""Global hotkey that can be swapped while running, plus "press a key to bind it"."""

import threading

MODIFIERS = {
    "ctrl": "<ctrl>", "ctrl_l": "<ctrl>", "ctrl_r": "<ctrl>",
    "alt": "<alt>", "alt_l": "<alt>", "alt_r": "<alt>", "alt_gr": "<alt>",
    "shift": "<shift>", "shift_l": "<shift>", "shift_r": "<shift>",
    "cmd": "<cmd>", "cmd_l": "<cmd>", "cmd_r": "<cmd>",
}
MOD_ORDER = ["<ctrl>", "<alt>", "<shift>", "<cmd>"]


def _keyboard():
    from pynput import keyboard  # imported lazily: fails without a display on Linux
    return keyboard


def prettyHotkey(combo: str) -> str:
    """'<ctrl>+<f8>' -> 'Ctrl+F8'"""
    return "+".join(p.strip("<>").upper() if len(p.strip("<>")) <= 3 else p.strip("<>").title()
                    for p in combo.split("+"))


def validHotkey(combo: str) -> bool:
    try:
        _keyboard().HotKey.parse(combo)
        return True
    except Exception:
        return False


class Hotkey:
    """Wraps pynput's GlobalHotKeys so the combo can be changed on the fly."""

    def __init__(self, combo: str, onPress):
        self.combo = combo
        self.onPress = onPress
        self.listener = None

    def start(self):
        kb = _keyboard()
        self.listener = kb.GlobalHotKeys({self.combo: self.onPress})
        self.listener.start()

    def change(self, combo: str):
        self.stop()
        self.combo = combo
        self.start()

    def stop(self):
        if self.listener:
            self.listener.stop()
            self.listener = None


def captureHotkey(timeout: float = 15) -> str | None:
    """Wait for the user to press a key (with optional Ctrl/Alt/Shift) and return
    it in pynput format, e.g. '<ctrl>+<f9>' or 'k'. None if nothing was pressed."""
    kb = _keyboard()
    held, result, done = set(), [None], threading.Event()

    def onPress(key):
        name = getattr(key, "name", None)
        if name in MODIFIERS:
            held.add(MODIFIERS[name])
            return
        if name:  # special key like f8, home, space
            main = f"<{name}>"
        elif key.char and key.char.isprintable():
            main = key.char.lower()
        elif getattr(key, "vk", None):  # Ctrl+letter etc. comes through as a control char
            main = f"<{key.vk}>"
        else:
            return
        mods = [m for m in MOD_ORDER if m in held]
        result[0] = "+".join(mods + [main])
        done.set()
        return False  # stop listening

    def onRelease(key):
        held.discard(MODIFIERS.get(getattr(key, "name", None)))

    with kb.Listener(on_press=onPress, on_release=onRelease) as listener:
        done.wait(timeout)
        listener.stop()
    return result[0]
