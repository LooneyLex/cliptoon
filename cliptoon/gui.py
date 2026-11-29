"""Cliptoon app window. Run with: python -m cliptoon"""

import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QSpinBox, QVBoxLayout, QWidget)

from . import devices, recorder, settings
from .ffmpegTools import findFfmpeg, pickEncoder
from .hotkeys import Hotkey, captureHotkey, prettyHotkey, validHotkey

TEST_LABEL = "Test pattern (no capture card)"
MAX_RECENT = 25


class Bridge(QObject):
    """Background threads talk to the window through these signals (Qt makes them thread-safe)."""
    started = Signal(object)        # ReplayBuffer
    startFailed = Signal(str)
    progress = Signal(str)
    saved = Signal(str)
    saveFailed = Signal(str)
    hotkeyPressed = Signal()
    hotkeyCaptured = Signal(object)  # combo string, or None


def ding():
    """Little sound so you know a clip saved while you're looking at the TV."""
    if sys.platform == "win32":
        import winsound
        winsound.MessageBeep(winsound.MB_OK)
    else:
        QApplication.beep()


def runInBackground(fn):
    threading.Thread(target=fn, daemon=True).start()


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Cliptoon")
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
        self.hotkey = None

        self.bridge = Bridge()
        self.bridge.started.connect(self.onStarted)
        self.bridge.startFailed.connect(self.onStartFailed)
        self.bridge.progress.connect(lambda text: self.detail.setText(text.strip()))
        self.bridge.saved.connect(self.onSaved)
        self.bridge.saveFailed.connect(lambda err: self.setStatus("Couldn't save clip", "error", err))
        self.bridge.hotkeyPressed.connect(self.saveClip)
        self.bridge.hotkeyCaptured.connect(self.onHotkeyCaptured)

        self.buildUi()
        self.refreshDevices()
        self.refreshClips()
        self.startHotkey()
        self.setStatus("Stopped", "idle")

        # Notice if FFmpeg dies (e.g. capture card unplugged).
        self.watchdog = QTimer(self, interval=1000, timeout=self.checkAlive)
        self.watchdog.start()

        # Start recording right away if there's a capture card (or test mode was picked before).
        if self.cfg["source"] == devices.TEST_SOURCE or self.deviceBox.currentData() != devices.TEST_SOURCE:
            QTimer.singleShot(0, self.startRecording)

    # ---------- layout ----------

    def buildUi(self):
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

        self.startBtn = QPushButton("Start recording")
        self.startBtn.clicked.connect(self.toggleRecording)
        self.saveBtn = QPushButton("Save clip now")
        self.saveBtn.clicked.connect(self.saveClip)
        buttons = QHBoxLayout()
        buttons.addWidget(self.startBtn)
        buttons.addWidget(self.saveBtn)

        self.clipList = QListWidget()
        self.clipList.itemDoubleClicked.connect(
            lambda item: QDesktopServices.openUrl(QUrl.fromLocalFile(item.data(Qt.UserRole))))

        layout = QVBoxLayout(self)
        layout.addWidget(self.status)
        layout.addWidget(self.detail)
        layout.addSpacing(8)
        layout.addLayout(form)
        layout.addSpacing(8)
        layout.addLayout(buttons)
        layout.addSpacing(8)
        layout.addWidget(QLabel("Recent clips (double-click to play):"))
        layout.addWidget(self.clipList, 1)
        self.updateFolderLabel()

    def setStatus(self, text: str, kind: str, detail: str = ""):
        colors = {"recording": "#d92b2b", "ok": "#2a9d3a", "error": "#d97a00", "idle": "gray", "busy": "#3a7bd5"}
        dot = "● " if kind == "recording" else ""
        self.status.setText(dot + text)
        self.status.setStyleSheet(f"color: {colors.get(kind, 'black')};")
        self.detail.setText(detail)

    def recordingStatus(self):
        audio = getattr(self.buf, "audioName", None)
        self.setStatus(f"Recording - press {prettyHotkey(self.cfg['hotkey'])} to clip", "recording",
                       f"{self.buf.modeText} · {self.encoder} · audio: {audio or 'none'}")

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
                                           log=self.bridge.progress.emit)
                buf.audioName = "test tone" if audio == "test" else audio
                self.bridge.started.emit(buf)
            except Exception as e:
                self.bridge.startFailed.emit(str(e))

        runInBackground(work)

    def onStarted(self, buf):
        self.starting = False
        self.buf = buf
        self.updateControls()
        self.recordingStatus()

    def onStartFailed(self, err: str):
        self.starting = False
        self.updateControls()
        self.setStatus("Couldn't start recording", "error",
                       "Is the capture card in use by another app (OBS, Discord, the camera app)?")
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

    def saveClip(self):
        buf = self.buf
        if not buf or not self.saving.acquire(blocking=False):
            return  # not recording, or already saving (ignore double presses)
        self.setStatus("Saving clip...", "busy", self.detail.text())

        def work():
            try:
                self.bridge.saved.emit(str(buf.saveClip()))
            except Exception as e:
                self.bridge.saveFailed.emit(str(e))
            finally:
                self.saving.release()

        runInBackground(work)

    def onSaved(self, path: str):
        ding()
        self.refreshClips()
        self.setStatus(f"Saved {Path(path).name}", "ok", "")
        QTimer.singleShot(2500, lambda: self.buf and not self.saving.locked() and self.recordingStatus())

    def refreshClips(self):
        self.clipList.clear()
        folder = Path(self.cfg["out"])
        clips = sorted(folder.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True) if folder.exists() else []
        for clip in clips[:MAX_RECENT]:
            item = QListWidgetItem(f"{clip.name}    ({clip.stat().st_size / 1e6:.0f} MB)")
            item.setData(Qt.UserRole, str(clip))
            self.clipList.addItem(item)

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

    def openFolder(self):
        folder = Path(self.cfg["out"])
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def onLengthChanged(self, secs: int):
        self.cfg["seconds"] = secs
        settings.save(self.cfg)
        if self.buf:
            self.buf.setSeconds(secs)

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

    # ---------- closing ----------

    def closeEvent(self, event):
        if self.hotkey:
            self.hotkey.stop()
        if self.buf:
            self.buf.stop()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Cliptoon")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
