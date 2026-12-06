"""Cliptoon app window. Run with: python -m cliptoon"""

import sys
import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QObject, QPointF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QDrag, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                               QPushButton, QSpinBox, QVBoxLayout, QWidget)

from . import __version__, clipLimit, compress, devices, previews, recorder, settings, updater
from .autoClip import AutoClipper
from .autoClipSettings import AutoClipSettings
from .splatoonEvents import SplatoonDetector
from .ffmpegTools import findFfmpeg, pickEncoder
from .gameWindow import GameWindow
from .liveFeed import LiveFeed
from .hotkeys import Hotkey, captureHotkey, prettyHotkey, validHotkey

TEST_LABEL = "Test pattern (no capture card)"
# Bundled files live in sys._MEIPASS in the built .exe, else at the project root.
ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets"
MAX_RECENT = 25
THUMB_SIZE = QSize(160, 90)
HOVER_DELAY_MS = 450   # how long the mouse rests on a clip before its preview plays


class Bridge(QObject):
    """Background threads talk to the window through these signals (Qt makes them thread-safe)."""
    started = Signal(object)        # ReplayBuffer
    startFailed = Signal(str)
    progress = Signal(str)
    saved = Signal(str)
    saveFailed = Signal(str)
    hotkeyPressed = Signal()
    autoTriggered = Signal(str, int)  # what happened, clip seconds
    hotkeyCaptured = Signal(object)  # combo string, or None
    compressProgress = Signal(float)
    compressed = Signal(str, str)    # path, description
    compressFailed = Signal(str)
    thumbReady = Signal(str, str)    # clip path, thumbnail path
    framesReady = Signal(str, object)  # clip path, list of JPEG frames
    updateFound = Signal(object)     # dict from updater.checkForUpdate
    updateProgress = Signal(float)
    updateReady = Signal(str)        # downloaded installer path
    updateFailed = Signal(str)


def ding():
    """Little sound so you know a clip saved while you're looking at the TV."""
    if sys.platform == "win32":
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    else:
        QApplication.beep()


def placeholderIcon() -> QIcon:
    """Grey box with a play triangle, shown until the real thumbnail is ready."""
    pix = QPixmap(THUMB_SIZE)
    pix.fill(QColor("#3a3a3a"))
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#9a9a9a"))
    w, h = THUMB_SIZE.width(), THUMB_SIZE.height()
    p.drawPolygon([QPointF(w / 2 - 10, h / 2 - 12), QPointF(w / 2 - 10, h / 2 + 12), QPointF(w / 2 + 12, h / 2)])
    p.end()
    return QIcon(pix)


def runInBackground(fn):
    threading.Thread(target=fn, daemon=True).start()


class ClipList(QListWidget):
    """Recent clips. Drag a clip out to drop the .mp4 into Discord, Explorer, a browser, etc."""
    dragStarting = Signal(object)   # the item being dragged

    def __init__(self):
        super().__init__()
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragOnly)
        self.setDefaultDropAction(Qt.CopyAction)

    def startDrag(self, supportedActions):
        item = self.currentItem()
        if not item:
            return
        self.dragStarting.emit(item)
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(item.data(Qt.UserRole))])  # a real file drop on Windows
        drag = QDrag(self)
        drag.setMimeData(data)
        icon = item.data(Qt.UserRole + 1) or item.icon()
        if not icon.isNull():
            drag.setPixmap(icon.pixmap(self.iconSize()))
        # Copy only, so dropping into Explorer never moves the clip out of the folder.
        drag.exec(Qt.CopyAction)


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Cliptoon {__version__}")
        self.setMinimumWidth(520)

        self.cfg = settings.load()
        recorder.cleanSettings(self.cfg)
        settings.save(self.cfg)
        self.ffmpeg = findFfmpeg()
        self.encoder = None
        self.audios: list[str] = []
        self.buf = None
        self.starting = False
        self.saving = threading.Lock()
        self.compressing = False
        self.compressTarget = "Discord"
        self.compressSrc = None    # clip being compressed, so the folder limit leaves it alone
        self.hotkey = None
        self.autoSaveReason = None

        self.bridge = Bridge()
        self.bridge.started.connect(self.onStarted)
        self.bridge.startFailed.connect(self.onStartFailed)
        self.bridge.progress.connect(lambda text: self.detail.setText(text.strip()))
        self.bridge.saved.connect(self.onSaved)
        self.bridge.saveFailed.connect(lambda err: self.setStatus("Couldn't save clip", "error", err))
        self.bridge.hotkeyPressed.connect(self.saveClip)
        self.bridge.autoTriggered.connect(lambda what, secs: self.saveClip(auto=what, seconds=secs))
        self.bridge.hotkeyCaptured.connect(self.onHotkeyCaptured)
        self.bridge.compressProgress.connect(
            lambda f: self.setStatus(f"Compressing for {self.compressTarget}... {f:.0%}", "busy",
                                     self.detail.text()))
        self.bridge.compressed.connect(self.onCompressed)
        self.bridge.compressFailed.connect(self.onCompressFailed)
        self.bridge.thumbReady.connect(self.onThumbReady)
        self.bridge.framesReady.connect(self.onFramesReady)

        # Clip thumbnails + hover previews (made in the background by FFmpeg).
        self.previewMaker = previews.PreviewMaker(self.ffmpeg, self.bridge.thumbReady.emit,
                                                  self.bridge.framesReady.emit)
        self.placeholder = placeholderIcon()
        self.hoverItem = None      # clip item under the mouse
        self.playing = None        # (item, frames, index) while a preview plays
        self.framesCache = {}      # clip path -> frames, for the last few hovered clips
        self.hoverTimer = QTimer(self, singleShot=True, interval=HOVER_DELAY_MS, timeout=self.onHoverRest)
        self.frameTimer = QTimer(self, interval=1000 // previews.PREVIEW_FPS, timeout=self.nextFrame)
        self.bridge.updateFound.connect(self.onUpdateFound)
        self.bridge.updateProgress.connect(
            lambda f: self.updateBtn.setText(f"Downloading update... {f:.0%}"))
        self.bridge.updateReady.connect(self.onUpdateReady)
        self.bridge.updateFailed.connect(self.onUpdateFailed)
        self.pendingUpdate = None
        self.autoClipper = AutoClipper(SplatoonDetector(), self.bridge.autoTriggered.emit)
        # Waits for the folder limit box to settle (typing 100 passes through 1 and 10).
        self.limitTimer = QTimer(self, singleShot=True, interval=1500, timeout=self.onLimitSettled)

        # Live copy of the game for the game window (what you share on Discord).
        self.liveFeed = LiveFeed()
        self.gameWindow = None

        self.buildUi()
        self.refreshDevices()
        self.refreshClips()
        # Already over the limit (e.g. first run with it)? Ask before deleting anything.
        QTimer.singleShot(0, lambda: self.askAboutLimit(offerRaise=True))
        self.startHotkey()
        self.setStatus("Stopped", "idle")

        # Notice if FFmpeg dies (e.g. capture card unplugged).
        self.watchdog = QTimer(self, interval=1000, timeout=self.checkAlive)
        self.watchdog.start()

        # Start recording right away if there's a capture card (or test mode was picked before).
        if self.cfg["source"] == devices.TEST_SOURCE or self.deviceBox.currentData() != devices.TEST_SOURCE:
            QTimer.singleShot(0, self.startRecording)

        # Look for a newer version on GitHub without slowing down startup.
        runInBackground(lambda: (u := updater.checkForUpdate()) and self.bridge.updateFound.emit(u))

    # ---------- layout ----------

    def buildUi(self):
        # Hidden until a newer release shows up on GitHub.
        self.updateBtn = QPushButton()
        self.updateBtn.setStyleSheet("background: #3a7bd5; color: white; font-weight: bold; padding: 6px;")
        self.updateBtn.clicked.connect(self.installUpdate)
        self.updateBtn.hide()

        self.status = QLabel()
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        self.status.setFont(font)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setStyleSheet("color: gray;")

        self.deviceBox = QComboBox()
        self.deviceBox.currentIndexChanged.connect(self.onDeviceChanged)
        self.refreshBtn = QPushButton("Refresh")
        self.refreshBtn.setToolTip("Look for capture cards again")
        self.refreshBtn.clicked.connect(self.refreshDevices)
        deviceRow = QHBoxLayout()
        deviceRow.addWidget(self.deviceBox, 1)
        deviceRow.addWidget(self.refreshBtn)

        self.audioBox = QComboBox()
        self.audioBox.currentIndexChanged.connect(self.onAudioChanged)

        self.lengthBox = QSpinBox()
        self.lengthBox.setRange(settings.MIN_SECONDS, settings.MAX_SECONDS)
        self.lengthBox.setSuffix(" seconds")
        self.lengthBox.setValue(self.cfg["seconds"])
        self.lengthBox.valueChanged.connect(self.onLengthChanged)

        self.hotkeyBtn = QPushButton(prettyHotkey(self.cfg["hotkey"]))
        self.hotkeyBtn.setToolTip("Click, then press the key you want to use for clipping")
        self.hotkeyBtn.clicked.connect(self.changeHotkey)

        self.folderLabel = QLabel()
        self.folderLabel.setTextInteractionFlags(Qt.TextSelectableByMouse)
        changeFolderBtn = QPushButton("Change")
        changeFolderBtn.clicked.connect(self.changeFolder)
        openFolderBtn = QPushButton("Open")
        openFolderBtn.clicked.connect(self.openFolder)
        folderRow = QHBoxLayout()
        folderRow.addWidget(self.folderLabel, 1)
        folderRow.addWidget(changeFolderBtn)
        folderRow.addWidget(openFolderBtn)

        form = QFormLayout()
        form.addRow("Capture card:", deviceRow)
        form.addRow("Audio:", self.audioBox)
        form.addRow("Clip length:", self.lengthBox)
        form.addRow("Clip hotkey:", self.hotkeyBtn)
        form.addRow("Clip folder:", folderRow)

        # Auto-clip: on/off switch, plus a settings window for which events and how long.
        self.autoBox = QCheckBox("Save clips by itself on splats, wipeouts and more")
        self.autoBox.setChecked(self.cfg["autoClip"])
        self.autoBox.toggled.connect(self.onAutoClipChanged)
        autoSettingsBtn = QPushButton("Settings")
        autoSettingsBtn.setToolTip("Pick which events get clipped, how long each clip is, and splat streaks")
        autoSettingsBtn.clicked.connect(self.openAutoClipSettings)
        autoRow = QHBoxLayout()
        autoRow.addWidget(self.autoBox, 1)
        autoRow.addWidget(autoSettingsBtn)
        if not SplatoonDetector.ready():
            self.autoBox.setChecked(False)
            self.autoBox.setEnabled(False)
            self.autoBox.setToolTip("Coming soon: needs real Splatoon footage to learn the HUD")
        form.addRow("Auto-clip:", autoRow)

        self.limitBox = QSpinBox()
        self.limitBox.setRange(0, clipLimit.MAX_GB)
        self.limitBox.setSuffix(" GB")
        self.limitBox.setSpecialValueText("Off")  # shown at 0
        self.limitBox.setKeyboardTracking(False)
        self.limitBox.setValue(self.cfg["folderLimitGb"])
        self.limitBox.setToolTip("When your clips add up to more than this, the oldest ones get deleted.\n"
                                 "Only Cliptoon's own clips (and their Discord/Twitter copies) are touched.\n"
                                 "Set to 0 to turn it off.")
        self.limitBox.valueChanged.connect(lambda: self.limitTimer.start())
        form.addRow("Folder limit:", self.limitBox)

        self.discordBox = QComboBox()
        for tier in compress.DISCORD_LIMITS:
            self.discordBox.addItem(compress.limitLabel(tier), tier)
        self.discordBox.setCurrentIndex(max(0, self.discordBox.findData(self.cfg["discord"])))
        self.discordBox.setToolTip("Your Discord upload limit. Compressed clips are made to fit under it.")
        self.discordBox.currentIndexChanged.connect(self.onDiscordChanged)
        form.addRow("Discord size:", self.discordBox)

        self.startBtn = QPushButton("Start recording")
        self.startBtn.clicked.connect(self.toggleRecording)
        self.saveBtn = QPushButton("Save clip now")
        self.saveBtn.clicked.connect(self.saveClip)
        buttons = QHBoxLayout()
        buttons.addWidget(self.startBtn)
        buttons.addWidget(self.saveBtn)
        self.gameBtn = QPushButton("Game window")
        self.gameBtn.setToolTip("Show the live game with sound. To stream on Discord, Go Live and share "
                                "this window instead of picking the capture card as your camera.")
        self.gameBtn.clicked.connect(self.openGameWindow)
        buttons.addWidget(self.gameBtn)

        self.clipList = ClipList()
        self.clipList.dragStarting.connect(self.onClipDrag)
        self.clipList.setIconSize(THUMB_SIZE)
        self.clipList.setSpacing(2)
        self.clipList.setMouseTracking(True)
        self.clipList.viewport().installEventFilter(self)
        self.clipList.setMinimumHeight(3 * (THUMB_SIZE.height() + 8))
        self.clipList.itemDoubleClicked.connect(
            lambda item: QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.UserRole))))

        layout = QVBoxLayout(self)
        layout.addWidget(self.updateBtn)
        layout.addWidget(self.status)
        layout.addWidget(self.detail)
        layout.addSpacing(8)
        layout.addLayout(form)
        layout.addSpacing(8)
        layout.addLayout(buttons)
        layout.addSpacing(8)
        layout.addWidget(QLabel("Recent clips (hover to preview, double-click to play, drag into Discord):"))
        layout.addWidget(self.clipList, 1)
        self.compressBtn = QPushButton("Compress for Discord")
        self.compressBtn.setToolTip("Make a copy of the selected clip that fits your Discord upload "
                                    "limit, and copy it so you can paste it straight into Discord")
        self.compressBtn.clicked.connect(lambda: self.compressSelected("Discord"))
        self.twitterBtn = QPushButton("Compress for Twitter")
        self.twitterBtn.setToolTip("Make a 1080p60 copy of the selected clip that Twitter accepts "
                             "(trimmed to the last 2:20 if longer), and copy it to the clipboard")
        self.twitterBtn.clicked.connect(lambda: self.compressSelected("Twitter"))
        compressRow = QHBoxLayout()
        compressRow.addWidget(self.compressBtn)
        compressRow.addWidget(self.twitterBtn)
        layout.addLayout(compressRow)
        self.updateFolderLabel()

    def setStatus(self, text: str, kind: str, detail: str = ""):
        colors = {"recording": "#d92b2b", "ok": "#2a9d3a", "error": "#d97a00", "idle": "gray", "busy": "#3a7bd5"}
        dot = "● " if kind == "recording" else ""
        self.status.setText(dot + text)
        self.status.setStyleSheet(f"color: {colors.get(kind, 'black')};")
        self.detail.setText(detail)

    def recordingStatus(self):
        audio = getattr(self.buf, "audioName", None)
        auto = " · auto-clip on" if self.autoClipper.enabled else ""
        self.setStatus(f"Recording - press {prettyHotkey(self.cfg['hotkey'])} to clip", "recording",
                       f"{self.buf.modeText} · {self.encoder} · audio: {audio or 'none'}{auto}")

    def updateControls(self):
        busy = self.buf is not None or self.starting
        for w in (self.deviceBox, self.audioBox, self.refreshBtn):
            w.setEnabled(not busy)
            w.setToolTip("Stop recording to change this" if busy else "")
        self.startBtn.setEnabled(not self.starting)
        self.startBtn.setText("Stop recording" if self.buf else "Start recording")
        self.saveBtn.setEnabled(self.buf is not None)

    # ---------- devices ----------

    def refreshDevices(self):
        videos, self.audios = devices.listDevices(self.ffmpeg)
        want = self.cfg["source"] if self.cfg["source"] in videos + [devices.TEST_SOURCE] else devices.pickVideo(videos)

        self.deviceBox.blockSignals(True)
        self.deviceBox.clear()
        for v in videos:
            self.deviceBox.addItem(v, v)
        self.deviceBox.addItem(TEST_LABEL, devices.TEST_SOURCE)
        self.deviceBox.setCurrentIndex(max(0, self.deviceBox.findData(want or devices.TEST_SOURCE)))
        self.deviceBox.blockSignals(False)

        self.audioBox.blockSignals(True)
        self.audioBox.clear()
        self.audioBox.addItem("Auto (match capture card)", "auto")
        self.audioBox.addItem("No audio", "none")
        for a in self.audios:
            self.audioBox.addItem(a, a)
        idx = self.audioBox.findData(self.cfg["audio"])
        self.audioBox.setCurrentIndex(idx if idx >= 0 else 0)
        self.audioBox.blockSignals(False)

        if not videos:
            self.setStatus("No capture card found", "error",
                           "Plug it in and hit Refresh. Any card that works as a webcam is fine.")

    def onDeviceChanged(self):
        self.cfg["source"] = self.deviceBox.currentData()
        settings.save(self.cfg)

    def onAudioChanged(self):
        self.cfg["audio"] = self.audioBox.currentData()
        settings.save(self.cfg)

    # ---------- recording ----------

    def toggleRecording(self):
        if self.buf:
            self.stopRecording()
        else:
            self.startRecording()

    def startRecording(self):
        if self.buf or self.starting:
            return
        source = self.deviceBox.currentData()
        self.cfg["source"] = source
        settings.save(self.cfg)
        self.starting = True
        self.updateControls()
        self.setStatus("Starting...", "busy", "Finding the best quality your capture card supports")

        def work():
            try:
                if not self.encoder:
                    self.encoder = pickEncoder(self.ffmpeg) if self.cfg["encoder"] == "auto" else self.cfg["encoder"]
                audio = recorder.resolveAudio(source, self.cfg["audio"], self.audios)
                buf = recorder.startBuffer(self.ffmpeg, source, audio, self.encoder, self.cfg,
                                           log=self.bridge.progress.emit, live=self.liveFeed)
                buf.audioName = "test tone" if audio == "test" else audio
                self.bridge.started.emit(buf)
            except Exception as e:
                self.bridge.startFailed.emit(str(e))

        runInBackground(work)

    def onStarted(self, buf):
        self.starting = False
        self.buf = buf
        buf.onFrame = self.autoClipper.onFrame
        self.applyAutoClip()
        self.updateControls()
        self.recordingStatus()

    def onStartFailed(self, err: str):
        self.starting = False
        self.updateControls()
        self.setStatus("Couldn't start recording", "error",
                       "Is the capture card in use by another app? To stream on Discord, use "
                       "Game window + Go Live instead of picking the card as your camera.")
        self.detail.setToolTip(err)

    def stopRecording(self):
        buf, self.buf = self.buf, None
        if buf:
            runInBackground(buf.stop)
        self.updateControls()
        self.setStatus("Stopped", "idle")

    def checkAlive(self):
        if self.buf and not self.buf.isRunning():
            log = self.buf.lastLog()
            self.buf.stop()
            self.buf = None
            self.updateControls()
            self.setStatus("Recording stopped", "error", "Capture card unplugged? Hit Start to try again.")
            self.detail.setToolTip(log)

    # ---------- clips ----------

    def saveClip(self, auto: str | None = None, seconds: int | None = None):
        """auto = what triggered it (e.g. "Triple splat"), or None if you pressed the key.
        seconds = clip length for auto clips (None = the normal clip length)."""
        buf = self.buf
        if not buf or not self.saving.acquire(blocking=False):
            return  # not recording, or already saving (ignore double presses)
        self.autoSaveReason = auto
        self.setStatus("Auto-clipping..." if auto else "Saving clip...", "busy", self.detail.text())

        def work():
            try:
                self.bridge.saved.emit(str(buf.saveClip(seconds)))
            except Exception as e:
                self.bridge.saveFailed.emit(str(e))
            finally:
                self.saving.release()

        runInBackground(work)

    def onSaved(self, path: str):
        ding()
        freed = self.applyLimit()
        self.refreshClips()
        reason = self.autoSaveReason
        note = f"Auto-clip: {reason}" if reason else ""
        self.setStatus(f"{'Auto-saved' if reason else 'Saved'} {Path(path).name}", "ok",
                       " · ".join(x for x in (note, freed) if x))
        self.backToRecordingStatusSoon(2500)

    def refreshClips(self, select: str | None = None):
        """Reload the clip list and select `select` (a path), or the newest clip."""
        self.stopPreview()
        self.hoverItem = None
        self.clipList.clear()
        folder = Path(self.cfg["out"])
        clips = sorted(folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.exists() else []
        clips = clips[:MAX_RECENT]
        for clip in clips:
            item = QListWidgetItem(f"{clip.name}\n{clip.stat().st_size / 1e6:.0f} MB")
            item.setData(Qt.UserRole, str(clip))
            self.setThumb(item)
            self.clipList.addItem(item)
            if str(clip) == select:
                self.clipList.setCurrentItem(item)
        if self.clipList.count() and not self.clipList.currentItem():
            self.clipList.setCurrentRow(0)
        for btn in (self.compressBtn, self.twitterBtn):
            btn.setEnabled(self.clipList.count() > 0 and not self.compressing)
        self.previewMaker.setClips(clips)

    # ---------- thumbnails + hover previews ----------

    def setThumb(self, item):
        """Show the clip's cached thumbnail, or the placeholder until it's made."""
        try:
            thumb = previews.thumbPath(Path(item.data(Qt.UserRole)))
        except OSError:
            thumb = None
        icon = QIcon(str(thumb)) if thumb and thumb.exists() else self.placeholder
        item.setIcon(icon)
        item.setData(Qt.UserRole + 1, icon)

    def itemForClip(self, clip: str):
        for i in range(self.clipList.count()):
            if self.clipList.item(i).data(Qt.UserRole) == clip:
                return self.clipList.item(i)
        return None

    def onThumbReady(self, clip: str, thumb: str):
        item = self.itemForClip(clip)
        if item:
            icon = QIcon(thumb)
            item.setData(Qt.UserRole + 1, icon)
            if not (self.playing and self.playing[0] is item):
                item.setIcon(icon)

    def eventFilter(self, obj, event):
        if obj is self.clipList.viewport():
            if event.type() == QEvent.MouseMove:
                item = self.clipList.itemAt(event.position().toPoint())
                if item is not self.hoverItem:
                    self.stopPreview()
                    self.hoverItem = item
                    if item:
                        self.hoverTimer.start()
            elif event.type() == QEvent.Leave:
                self.stopPreview()
                self.hoverItem = None
        return super().eventFilter(obj, event)

    def onHoverRest(self):
        item = self.hoverItem
        if not item:
            return
        clip = item.data(Qt.UserRole)
        if clip in self.framesCache:
            self.playPreview(item, self.framesCache[clip])
        else:
            self.previewMaker.wantFrames(Path(clip))  # answers with onFramesReady

    def onFramesReady(self, clip: str, frames: list):
        if not frames:
            return
        self.framesCache[clip] = frames
        while len(self.framesCache) > 4:  # keep memory small
            self.framesCache.pop(next(iter(self.framesCache)))
        if self.hoverItem and self.hoverItem.data(Qt.UserRole) == clip and not self.playing:
            self.playPreview(self.hoverItem, frames)

    def playPreview(self, item, frames):
        self.playing = [item, frames, 0]
        self.nextFrame()
        self.frameTimer.start()

    def nextFrame(self):
        if not self.playing:
            return
        item, frames, i = self.playing
        pix = QPixmap()
        if pix.loadFromData(frames[i % len(frames)], "JPG"):
            item.setIcon(QIcon(pix))
        self.playing[2] = i + 1  # loops when it reaches the end

    def stopPreview(self):
        self.hoverTimer.stop()
        self.frameTimer.stop()
        if self.playing:
            item = self.playing[0]
            self.playing = None
            item.setIcon(item.data(Qt.UserRole + 1) or self.placeholder)

    def onClipDrag(self, item):
        self.stopPreview()
        self.hoverItem = None
        clip = Path(item.data(Qt.UserRole))
        name, limitMb = compress.DISCORD_LIMITS.get(self.cfg["discord"], compress.DISCORD_LIMITS["free"])
        try:
            tooBig = clip.stat().st_size > limitMb * 1e6
        except OSError:
            tooBig = False
        if tooBig:
            self.setStatus(f"Heads up: {clip.name} is over the {name} {limitMb} MB limit",
                           "error", "Hit Compress for Discord first, then drag the discord copy")
            self.backToRecordingStatusSoon(6000)

    def updateFolderLabel(self):
        self.folderLabel.setText(self.cfg["out"])
        self.folderLabel.setToolTip(self.cfg["out"])

    def changeFolder(self):
        folder = QFileDialog.getExistingDirectory(self, "Where should clips go?", self.cfg["out"])
        if not folder:
            return
        self.cfg["out"] = folder
        settings.save(self.cfg)
        if self.buf:
            self.buf.clipDir = Path(folder)
            self.buf.clipDir.mkdir(parents=True, exist_ok=True)
        self.updateFolderLabel()
        self.refreshClips()
        self.askAboutLimit(offerRaise=True)  # the new folder might already be over the limit

    def openFolder(self):
        folder = Path(self.cfg["out"])
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def onLengthChanged(self, secs: int):
        self.cfg["seconds"] = secs
        settings.save(self.cfg)
        if self.buf:
            self.buf.setSeconds(secs)

    # ---------- auto-clip ----------

    def onAutoClipChanged(self):
        self.cfg["autoClip"] = self.autoBox.isChecked()
        settings.save(self.cfg)
        self.applyAutoClip()
        if self.buf and not self.saving.locked() and not self.compressing:
            self.recordingStatus()

    def openAutoClipSettings(self):
        dialog = AutoClipSettings(self, self.cfg["autoEvents"], self.cfg["autoSplatStreak"])
        if dialog.exec():
            self.cfg["autoEvents"], self.cfg["autoSplatStreak"] = dialog.values()
            settings.save(self.cfg)
            self.applyAutoClip()

    def applyAutoClip(self):
        self.autoClipper.configure(self.cfg["autoEvents"], self.cfg["autoSplatStreak"])
        self.autoClipper.enabled = self.cfg["autoClip"] and SplatoonDetector.ready() and self.autoClipper.wants()
        if self.buf:  # keep enough recorded for the longest auto clip
            self.buf.setRetainSeconds(AutoClipper.longestClip(self.cfg["autoEvents"])
                                      if self.autoClipper.enabled else 0)

    # ---------- folder size limit ----------

    def applyLimit(self, keep=()) -> str:
        """Delete the oldest clips if the folder is over the limit. Returns a note for the status line."""
        keep = [*keep, *([self.compressSrc] if self.compressSrc else [])]
        count, freed = clipLimit.enforce(Path(self.cfg["out"]), self.cfg["folderLimitGb"], keep)
        return clipLimit.describe(count, freed) if count else ""

    def onLimitSettled(self):
        new = self.limitBox.value()
        if new == self.cfg["folderLimitGb"]:
            return
        old = self.cfg["folderLimitGb"]
        self.cfg["folderLimitGb"] = new
        if not self.askAboutLimit():
            self.cfg["folderLimitGb"] = old
            self.limitBox.blockSignals(True)
            self.limitBox.setValue(old)
            self.limitBox.blockSignals(False)
        settings.save(self.cfg)

    def askAboutLimit(self, offerRaise: bool = False) -> bool:
        """If the limit would delete clips, ask first. Returns False if the user said no."""
        folder, limit = Path(self.cfg["out"]), self.cfg["folderLimitGb"]
        doomed = clipLimit.toDelete(folder, limit, [self.compressSrc] if self.compressSrc else [])
        if not doomed:
            return True
        total = clipLimit.folderSize(folder) / clipLimit.GB
        gone = sum(size for _, size in doomed) / clipLimit.GB
        box = QMessageBox(self)
        box.setWindowTitle("Clip folder limit")
        box.setIcon(QMessageBox.Warning)
        box.setText(f"Your clips take up {total:.1f} GB, over the {limit} GB folder limit.\n\n"
                    f"Delete the {len(doomed)} oldest clip{'s' if len(doomed) != 1 else ''} "
                    f"({gone:.1f} GB) to get under it? This can't be undone.")
        deleteBtn = box.addButton("Delete old clips", QMessageBox.DestructiveRole)
        if offerRaise:
            raised = int(total) + 1
            keepBtn = box.addButton(f"Raise limit to {raised} GB", QMessageBox.RejectRole)
        else:
            keepBtn = box.addButton("Cancel", QMessageBox.RejectRole)
        box.setDefaultButton(keepBtn)
        box.exec()
        if box.clickedButton() != deleteBtn:
            if offerRaise:  # otherwise the next save would delete them without asking
                self.cfg["folderLimitGb"] = raised
                self.limitBox.blockSignals(True)
                self.limitBox.setValue(raised)
                self.limitBox.blockSignals(False)
                settings.save(self.cfg)
            return False
        freed = self.applyLimit()
        self.refreshClips()
        if freed:
            self.detail.setText(freed)
        return True

    # ---------- discord ----------

    def onDiscordChanged(self):
        self.cfg["discord"] = self.discordBox.currentData()
        settings.save(self.cfg)

    def compressSelected(self, target: str = "Discord"):
        item = self.clipList.currentItem()
        if not item or self.compressing:
            return
        src, tier = Path(item.data(Qt.UserRole)), self.cfg["discord"]
        self.compressing = True
        self.compressTarget = target
        self.compressSrc = src
        self.compressBtn.setEnabled(False)
        self.twitterBtn.setEnabled(False)
        self.setStatus(f"Compressing for {target}...", "busy", self.detail.text())

        def work():
            try:
                if not self.encoder:
                    self.encoder = pickEncoder(self.ffmpeg) if self.cfg["encoder"] == "auto" else self.cfg["encoder"]
                if target == "Twitter":
                    out, desc = compress.compressForTwitter(self.ffmpeg, self.encoder, src,
                                                      onProgress=self.bridge.compressProgress.emit)
                else:
                    out, desc = compress.compressClip(self.ffmpeg, self.encoder, src, tier,
                                                      onProgress=self.bridge.compressProgress.emit)
                self.bridge.compressed.emit(str(out), desc)
            except Exception as e:
                self.bridge.compressFailed.emit(str(e))

        runInBackground(work)

    def onCompressed(self, path: str, desc: str):
        self.compressing = False
        self.compressSrc = None
        freed = self.applyLimit(keep=[path])
        self.refreshClips(select=path)
        # Put the file on the clipboard so Ctrl+V in Discord (or Twitter) attaches it.
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(path)])
        QApplication.clipboard().setMimeData(data)
        ding()
        how = "paste it with Ctrl+V" if self.compressTarget == "Discord" else "paste or drag it into your post"
        self.setStatus(f"Ready for {self.compressTarget} - {how}", "ok",
                       f"{Path(path).name}: {desc}" + (f"\n{freed}" if freed else ""))
        self.compressTarget = "Discord"
        self.backToRecordingStatusSoon(6000)

    def onCompressFailed(self, err: str):
        self.compressing = False
        self.compressSrc = None
        self.compressTarget = "Discord"
        self.refreshClips(select=str(self.clipList.currentItem().data(Qt.UserRole))
                          if self.clipList.currentItem() else None)
        self.setStatus("Couldn't compress", "error", err.splitlines()[0])
        self.detail.setToolTip(err)
        self.backToRecordingStatusSoon(8000)

    def backToRecordingStatusSoon(self, ms: int):
        QTimer.singleShot(ms, lambda: self.buf and not self.saving.locked()
                          and not self.compressing and self.recordingStatus())

    # ---------- hotkey ----------

    def startHotkey(self):
        try:
            self.hotkey = Hotkey(self.cfg["hotkey"], self.bridge.hotkeyPressed.emit)
            self.hotkey.start()
        except Exception:
            self.hotkey = None
            self.hotkeyBtn.setEnabled(False)
            self.hotkeyBtn.setToolTip("Global hotkeys don't work on this system")

    def changeHotkey(self):
        if not self.hotkey:
            return
        self.hotkey.stop()  # so pressing the old key now doesn't save a clip
        self.hotkeyBtn.setText("Press a key...")
        self.hotkeyBtn.setEnabled(False)
        runInBackground(lambda: self.bridge.hotkeyCaptured.emit(captureHotkey()))

    def onHotkeyCaptured(self, combo):
        if combo and validHotkey(combo):
            self.cfg["hotkey"] = combo
            settings.save(self.cfg)
        self.hotkey.change(self.cfg["hotkey"])
        self.hotkeyBtn.setText(prettyHotkey(self.cfg["hotkey"]))
        self.hotkeyBtn.setEnabled(True)
        if self.buf:
            self.recordingStatus()

    # ---------- updates ----------

    def onUpdateFound(self, update: dict):
        self.pendingUpdate = update
        how = "click to update" if updater.canSelfUpdate() and update["url"] else "click to download"
        self.updateBtn.setText(f"Cliptoon {update['version']} is out - {how}")
        self.updateBtn.setToolTip("Downloads and installs the new version, then reopens Cliptoon. "
                                  "Your settings and clips stay put.")
        self.updateBtn.show()

    def installUpdate(self):
        update = self.pendingUpdate
        if not update:
            return
        if not (updater.canSelfUpdate() and update["url"]):
            QDesktopServices.openUrl(QUrl(update["page"]))
            return
        if self.saving.locked() or self.compressing:
            self.updateBtn.setText("Finishing your clip first - click again in a sec")
            return
        self.updateBtn.setEnabled(False)
        self.updateBtn.setText("Downloading update...")

        def work():
            try:
                path = updater.downloadInstaller(update, onProgress=self.bridge.updateProgress.emit)
                self.bridge.updateReady.emit(str(path))
            except Exception as e:
                self.bridge.updateFailed.emit(str(e))

        runInBackground(work)

    def onUpdateReady(self, path: str):
        self.updateBtn.setText("Installing update - Cliptoon will reopen in a moment")
        try:
            updater.runInstaller(Path(path))
        except Exception as e:
            self.onUpdateFailed(str(e))
            return
        self.close()  # stops recording + hotkey so the installer can replace the files

    def onUpdateFailed(self, err: str):
        self.updateBtn.setEnabled(True)
        self.updateBtn.setText(f"Update didn't download ({err.splitlines()[0][:60]}) - click to retry")

    # ---------- closing ----------

    def openGameWindow(self):
        if not self.gameWindow:
            self.gameWindow = GameWindow(self.liveFeed)
        self.gameWindow.showNormal()
        self.gameWindow.raise_()
        self.gameWindow.activateWindow()

    def closeEvent(self, event):
        if self.gameWindow:
            self.gameWindow.close()
        self.previewMaker.stop()
        if self.hotkey:
            self.hotkey.stop()
        if self.buf:
            self.buf.stop()
        self.liveFeed.close()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Cliptoon")
    app.setWindowIcon(QIcon(str(ASSETS / "cliptoonIcon.png")))
    if sys.platform == "win32":
        # Makes the taskbar show our icon instead of Python's.
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Cliptoon.App")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
