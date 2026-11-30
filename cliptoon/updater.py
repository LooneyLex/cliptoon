"""Checks GitHub for a newer Cliptoon release and installs it.

The release workflow attaches CliptoonSetup.exe to every v* release. Updating = download that,
run it silently over the current install (same Inno AppId, so it replaces in place), quit, and
the installer relaunches the app when it's done (see /RELAUNCH=1 in installer/cliptoonSetup.iss).
Everything here fails quietly: offline or GitHub down just means no update notice.
"""

import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

from . import __version__

REPO = "LooneyLex/cliptoon"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
INSTALLER_NAME = "CliptoonSetup.exe"
HEADERS = {"User-Agent": "Cliptoon-updater", "Accept": "application/vnd.github+json"}


def parseVersion(text: str) -> tuple[int, ...]:
    """'v0.1.10' -> (0, 1, 10). Anything unparseable -> () so it never counts as newer."""
    m = re.match(r"v?(\d+(?:\.\d+)*)", text.strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def isNewer(latest: str, current: str = __version__) -> bool:
    a, b = parseVersion(latest), parseVersion(current)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def canSelfUpdate() -> bool:
    """Only the installed Windows .exe can swap itself out. Running from source just links."""
    return sys.platform == "win32" and getattr(sys, "frozen", False)


def checkForUpdate(timeout: float = 8) -> dict | None:
    """Returns {"version", "page", "url", "size"} if a newer release exists, else None."""
    try:
        req = urllib.request.Request(LATEST_API, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
        if data.get("draft") or data.get("prerelease"):
            return None
        tag = data.get("tag_name", "")
        if not isNewer(tag):
            return None
        asset = next((a for a in data.get("assets", []) if a.get("name") == INSTALLER_NAME), None)
        return {
            "version": tag.lstrip("v"),
            "page": data.get("html_url") or RELEASES_PAGE,
            "url": asset["url"] if asset else None,  # API link: ask for octet-stream to get the file
            "fallbackUrl": asset.get("browser_download_url") if asset else None,
            "size": asset.get("size") if asset else None,
        }
    except Exception:
        return None


def downloadInstaller(update: dict, onProgress=None) -> Path:
    """Downloads the installer to a temp folder. onProgress gets 0..1."""
    folder = Path(tempfile.mkdtemp(prefix="cliptoonUpdate"))
    path = folder / f"CliptoonSetup-{update['version']}.exe"
    try:
        _download(update["url"], {"Accept": "application/octet-stream"}, path, update, onProgress)
    except Exception:
        if not update.get("fallbackUrl"):
            raise
        _download(update["fallbackUrl"], {}, path, update, onProgress)
    return path


def _download(url: str, extraHeaders: dict, path: Path, update: dict, onProgress):
    req = urllib.request.Request(url, headers={"User-Agent": HEADERS["User-Agent"], **extraHeaders})
    with urllib.request.urlopen(req, timeout=30) as r, open(path, "wb") as f:
        total = update.get("size") or int(r.headers.get("Content-Length") or 0)
        done = 0
        while chunk := r.read(256 * 1024):
            f.write(chunk)
            done += len(chunk)
            if onProgress and total:
                onProgress(min(done / total, 1.0))
    if update.get("size") and path.stat().st_size != update["size"]:
        raise RuntimeError("Download got cut off, try again")


def runInstaller(path: Path):
    """Starts the installer detached so it keeps going after we quit.
    /SILENT shows just a progress bar (no wizard pages), keeps the old install folder and
    desktop-icon choice, closes Cliptoon if it's somehow still open, then relaunches it."""
    args = [str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
            "/CLOSEAPPLICATIONS", "/FORCECLOSEAPPLICATIONS", "/RELAUNCH=1"]
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(args, creationflags=flags, close_fds=True)
