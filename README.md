# Cliptoon

Clip Splatoon (or anything) straight from your capture card to your PC in good quality.
Always recording in the background; press a key to save the last 30 seconds.

Works with any capture card that shows up as a webcam (pretty much all USB ones).

## Run it (Windows)

```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

python -m cliptoon --list-devices          # see your capture card's name
python -m cliptoon                         # auto-picks the capture card
python -m cliptoon --source "Your Webcam"  # use a webcam for testing
python -m cliptoon --source test           # fake test pattern, no hardware
```

Press **F8** (or Enter in the terminal) to save a clip. Clips go to `Videos\Cliptoon`.

### Changing the hotkey and clip length

While it's running, type:
- `key` and then press the new hotkey (Ctrl/Alt/Shift combos work)
- `length 60` to make clips 60 seconds (5 to 300)
- `settings` to see what's set

Or pass them when starting: `--hotkey "<ctrl>+<f9>"`, `--seconds 60`.
Other options: `--bitrate 40`, `--audio "Device name"`, `--out folder`, `--reset`.

Settings are remembered between runs (`%APPDATA%\Cliptoon\settings.json`).

## How it works

FFmpeg records 2-second chunks to a temp folder and old chunks get deleted.
Saving a clip stitches the newest chunks together with no re-encoding, so it's instant and loses no quality.
GPU encoding is picked automatically (NVIDIA > Intel > AMD > CPU).

## Roadmap

1. ~~Replay buffer + hotkey~~
2. App window + settings (PySide6)
3. Installer for friends (PyInstaller)
4. Full match recording
5. Auto-detect deaths, splats, specials for VOD review
6. Live auto-clipping
