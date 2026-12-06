# Cliptoon

Clip Splatoon (or anything) straight from your capture card to your PC in better quality.
Always recording in the background; press a key to save the clip.

Works with any capture card that shows up as a webcam (pretty much all USB ones).

## Install (Windows)

Download **CliptoonSetup.exe** from the [latest release](https://github.com/LooneyLex/cliptoon/releases/latest) and run it.
No admin needed. Windows may say "Windows protected your PC" because the app isn't signed:
click **More info**, then **Run anyway**.

## Run from source (Windows)

```
py -m pip install -r requirements.txt
py -m cliptoon
```

That opens the app window. It finds your capture card and starts recording on its own.
Press **F8** (anywhere, even with the game in front) to save the last 30 seconds.
You'll hear a ding, and the clip shows up in the list and in `Videos\Cliptoon`.

In the window you can change the capture card, audio, clip length, hotkey (click it,
then press the new key) and clip folder. Double-click a clip to play it, or drag it straight into Discord (or a folder, browser, etc).
Settings are remembered (`%APPDATA%\Cliptoon\settings.json`).

### Folder limit

Clips add up fast at 4K. **Folder limit** (25 GB by default) deletes the oldest clips when your
clips go over it. Only Cliptoon's own `Cliptoon YYYY-MM-DD 001.mp4` clips and their Discord/Twitter
copies count and get deleted; anything else in the folder is left alone, and the newest clip always stays.
If you're already over when you set it, it asks first. Set it to 0 (shows "Off") to turn it off.

### Sending clips on Discord

Set **Discord size** to your plan: Free (20 MB), Nitro Basic (50 MB) or Nitro (500 MB).
Pick a clip and hit **Compress for Discord**. It makes a `... discord.mp4` copy that fits,
lowering resolution only if it has to, and copies it so you can just **Ctrl+V** in Discord.
A 30s 1080p60 clip stays 1080p60 at 20 MB.

### Posting clips on Twitter

Hit **Compress for Twitter** for a `... twitter.mp4` copy: 1080p60 H.264 at about 10 Mbps,
the format Twitter handles best. Clips over 2:20 (the free-account limit) keep the last 2:20.
It's copied to the clipboard too, or just drag it into your post.

### Terminal mode

Everything also works without the window, by adding `--cli`:

```
py -m cliptoon --cli --list-devices
py -m cliptoon --cli --source "Your Webcam" --seconds 60 --hotkey "<ctrl>+<f9>"
```

While it's running type `key` (rebind hotkey), `length 60`, `limit 25` (folder limit in GB), `settings` or `quit`.
Other options: `--size 1920x1080` (lock a resolution), `--bitrate 40`, `--audio "Device name"`,
`--out folder`, `--folder-limit 25`, `--reset`.

## How it works
Not gonna hold you, this is mostly vibecoded. If you don't like that, don't use it!

FFmpeg records 2-second chunks to a temp folder and old chunks get deleted.
Saving a clip stitches the newest chunks together with no re-encoding, so it's instant and loses no quality.
GPU encoding is picked automatically (NVIDIA > Intel > AMD > CPU).

Resolution is automatic: it tries 4K60, 4K30, 1440p60, 1080p60, 1080p30, 720p60, 720p30,
then the device's own default, and uses the first one the capture card accepts.
4K/1440p are skipped when only CPU encoding is available. Bitrate scales with the mode
(1080p60 = 35 Mbps, 4K60 = 92 Mbps). A 30s clip is ~130 MB at 1080p60, ~350 MB at 4K60.

## Making a release

Bump `__version__` in `cliptoon/__init__.py`, commit, then `git tag v<version> && git push --tags`.
GitHub builds the installer, self-tests the app (records, saves and compresses a clip) and
publishes the release.

## Roadmap

1. ~~Replay buffer + hotkey~~
2. ~~App window + settings (PySide6)~~
3. ~~"Compress for Discord" button (Free / Nitro Basic / Nitro sizes)~~
4. ~~Installer for friends (PyInstaller + Inno Setup, built on GitHub Actions)~~
5. Full match recording?
6. Auto-detect deaths, splats, specials for VOD review?
7. Live auto-clipping?
