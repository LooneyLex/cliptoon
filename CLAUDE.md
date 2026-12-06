# Cliptoon

Standalone Windows app that records from any capture card (made for Switch 2 / Splatoon) with an
always-on replay buffer: press a hotkey to save the last N seconds as an MP4. The point is better
quality than the Switch's built-in clips, straight to the PC.

## Who it's for / decisions already made

- For Splatoon players who **won't set up OBS**. Don't suggest OBS as the solution. Keep it
  plug-and-play: auto-pick device, encoder, resolution, bitrate.
- Windows first. Any capture card that shows up as a webcam (DirectShow) works.
- Owner knows Python but wants Claude to write the code. Keep explanations short and casual.
- No image generation. The icon (`assets/cliptoonIcon.*`) is a placeholder cropped from the owner's
  own image until their bf makes a real logo; swap it in when given one.
- New files are named in camelCase (tool-generated files keep their names).

## Layout

- `cliptoon/gui.py` - PySide6 window (default when run with no args)
- `cliptoon/cli.py` - terminal mode (`--cli`)
- `cliptoon/recorder.py` - shared startup: settings cleanup, audio pick, resolution ladder
  (4K60 -> ... -> 720p30 -> device default; 4K/1440p skipped on CPU encoding)
- `cliptoon/liveFeed.py` + `gameWindow.py` - "Game window": the recording FFmpeg also sends 720p BGRA
  frames + PCM sound over two localhost sockets; the window draws them and plays sound (sounddevice)
  while open. Lex streams by sharing this window in Discord Go Live, since Discord can't open the card too
- `cliptoon/replayBuffer.py` - FFmpeg writes 2s .ts chunks to a per-session temp folder; saving
  concatenates the newest chunks with `-c copy` (instant, no quality loss)
- `cliptoon/autoClip.py` - auto-clip: FFmpeg's extra output pipes small 960x540@5fps BGR frames;
  `AutoClipper` turns detector events into saves. Per-event on/off + clip length ("seconds before"),
  plus a splat streak (only clip once X splats land within the splat clip length). Events close
  together join one clip; it saves ~4s after the last one (max 15s wait). Lex picked Splatoon events
  only (no audio trigger, no win/loss). `autoClipSettings.py` is the settings window.
- `cliptoon/splatoonEvents.py` - HUD detector (numpy, ~5 ms/frame) for splat (bottom "Splatted X!" banner:
  skull icon in `hudRefs/skull.npy`, new = bottom text changed AND old one moved up a slot or faded,
  since map/popups cover it), death ("Respawn in" text, `hudRefs/respawn.npy`), wipeout (4 enemy icons
  grey X + clock box + ally icons in color, so the map and "GAME!" screens don't count), special (ring
  white "Press R" -> orange again within 1s, no death within 1.5s). Tuned on Lex's clips 002-003
  (Dec 2026, 1080p60); retune spots if Nintendo changes the HUD
- `cliptoon/compress.py` - "Compress for Discord" (Free 20 MB / Nitro Basic 50 MB / Nitro 500 MB,
  limits checked Nov 2026), GPU re-encode, retries smaller if over, copies file to clipboard
- `cliptoon/clipLimit.py` - folder size limit (default 25 GB, 0 = off): deletes oldest clips after each
  save/compress. Only touches files named like `Cliptoon 2026-11-29 001[ discord|twitter].mp4` in the
  folder itself, never the newest clip or the one being compressed; asks before deleting when a
  startup/setting/folder change puts it over
- `cliptoon/previews.py` - recent clips thumbnails + hover previews: FFmpeg makes a 320px JPEG and a
  256px/15fps .mjpeg (back-to-back JPEGs, no video player needed) per clip on one low-priority
  background thread, cached in `%APPDATA%\Cliptoon\previews`; the list flips frames on hover. Clips drag out
  as files (copy only) into Discord/Explorer (`ClipList` in gui.py)
- `cliptoon/devices.py`, `ffmpegTools.py` (encoder pick NVENC > QSV > AMF > x264, hidden FFmpeg
  windows), `hotkeys.py` (pynput, click-to-rebind), `settings.py` (`%APPDATA%\Cliptoon\settings.json`)
- `cliptoon/updater.py` - on launch checks the latest GitHub release; clicking the blue banner downloads
  CliptoonSetup.exe and runs it `/SILENT /RELAUNCH=1` (the .iss reopens the app). Keep the Inno AppId!
- `cliptoonApp.py` - PyInstaller entry point; `--selftest out.txt` records, saves and compresses a clip
- `installer/cliptoonSetup.iss` - Inno Setup, per-user install, no admin
- `.github/workflows/buildWindows.yml` - builds + self-tests on Windows; tags `v*` publish a release

## Dev

```
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
py -m cliptoon                 # window
py -m cliptoon --cli --source test   # fake input, no hardware
```

Microsoft Store Python + PySide6 hits the 260-char path limit outside a venv, so use the venv.

Release: bump `__version__` in `cliptoon/__init__.py`, commit, `git tag v<version>`, push the tag.

## Status (end of Nov 2026)

Done: replay buffer + hotkey, app window, Discord compression, installer, Twitter compression, clip previews, auto-update (v1.12 released), clip folder size limit.
Tested only with a fake test pattern, a laptop webcam and CI. **Never tested yet with a real
capture card / Switch 2 / real Splatoon footage, or pasting into Discord.** That's the next step.

Things to check in real testing:
- Which mode the card picks (status line shows it); fake-4K upscaling would mean locking 1080p
- Capture card audio auto-pairing
- Compression quality on real Splatoon footage at 20 MB
- Hotkey rebind button, save ding, Ctrl+V into Discord

Roadmap after that:
5. Full match recording
6. Auto-detect deaths, splats, specials for VOD review (OpenCV template matching on fixed HUD
   regions; needs real recorded matches as reference)
7. Live auto-clipping
