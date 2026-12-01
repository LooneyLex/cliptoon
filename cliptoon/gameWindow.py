"""A window showing the live game with sound, for sharing with Discord's Go Live.

Discord can't use the capture card while Cliptoon has it, so share this window instead.
Double-click (or F11) for fullscreen, Esc to leave it.
"""

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

from .liveFeed import FRAME_BYTES, HEIGHT, WIDTH, LiveFeed


class GameWindow(QWidget):
    def __init__(self, feed: LiveFeed):
        super().__init__(None, Qt.Window)
        self.feed = feed
        self.shownId = -1
        self.setWindowTitle("Cliptoon game")
        self.resize(WIDTH, HEIGHT)
        self.setMinimumSize(320, 180)
        self.timer = QTimer(self, interval=8, timeout=self.checkFrame)  # 120 checks/s

    def showEvent(self, event):
        self.feed.setSound(True)
        self.timer.start()
        super().showEvent(event)

    def closeEvent(self, event):
        self.timer.stop()
        self.feed.setSound(False)
        super().closeEvent(event)

    def checkFrame(self):
        if self.feed.frameId != self.shownId:
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("black"))
        frame = self.feed.frame
        self.shownId = self.feed.frameId
        if frame and len(frame) == FRAME_BYTES:
            img = QImage(frame, WIDTH, HEIGHT, WIDTH * 4, QImage.Format_RGB32)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(self.fitRect(), img)
        else:
            p.setPen(QColor("gray"))
            p.drawText(self.rect(), Qt.AlignCenter,
                       "Waiting for the game...\nThe game shows here while Cliptoon is recording.")

    def fitRect(self) -> QRect:
        """Biggest 16:9 area that fits the window, centered."""
        w = min(self.width(), self.height() * WIDTH // HEIGHT)
        h = w * HEIGHT // WIDTH
        return QRect((self.width() - w) // 2, (self.height() - h) // 2, w, h)

    def mouseDoubleClickEvent(self, event):
        self.toggleFullscreen()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_F11:
            self.toggleFullscreen()
        elif event.key() == Qt.Key_Escape and self.isFullScreen():
            self.showNormal()
        else:
            super().keyPressEvent(event)

    def toggleFullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()
