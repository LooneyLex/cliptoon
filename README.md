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
Other options: `--size 1920x1080` (lock a resolution), `--bitrate 40`, `--audio "Device name"`, `--out folder`, `--reset`.

Settings are remembered between runs (`%APPDATA%\Cliptoon\settings.json`).

## How it works

FFmpeg records 2-second chunks to a temp folder and old chunks get deleted.
Saving a clip stitches the newest chunks together with no re-encoding, so it's instant and loses no quality.
GPU encoding is picked automatically (NVIDIA > Intel > AMD > CPU).

Resolution is automatic: it tries 4K60, 4K30, 1440p60, 1080p60, 1080p30, 720p60, 720p30,
then the device's own default, and uses the first one the capture card accepts.
4K/1440p are skipped when only CPU encoding is available. Bitrate scales with the mode
(1080p60 = 35 Mbps, 4K60 = 92 Mbps). A 30s clip is ~130 MB at 1080p60, ~350 MB at 4K60.

## Roadmap

1. ~~Replay buffer + hotkey~~
2. App window + settings (PySide6)
3. "Compress for Discord" button: shrink a clip under Discord's upload limit (GPU re-encode, pick target size)
4. Installer for friends (PyInstaller)
5. Full match recording
6. Auto-detect deaths, splats, specials for VOD review
7. Live auto-clipping
