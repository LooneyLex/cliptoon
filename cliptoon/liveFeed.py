"""Live copy of the game (picture + sound) for the game window.

Windows only lets one app open a capture card, so Discord can't use the card while Cliptoon
records. Instead the recording FFmpeg also sends a live copy over two local sockets: raw frames
and raw audio. The game window shows them, and Discord's Go Live shares that window.
Frames that come in faster than the window draws them are just replaced (never queued), so a slow
window can't hold up the recording.
"""

import socket
import threading

try:
    import sounddevice
except Exception:  # PortAudio missing: the game window still works, just without sound
    sounddevice = None

WIDTH, HEIGHT = 1280, 720            # Discord Go Live streams at 720p unless you have Nitro
FRAME_BYTES = WIDTH * HEIGHT * 4     # BGRA, which Qt draws without converting
RATE, CHANNELS = 48000, 2
MAX_AUDIO_DELAY = 0.12               # seconds; older sound gets dropped so it stays in sync


class LiveFeed:
    def __init__(self):
        self.frame: bytes | None = None
        self.frameId = 0               # goes up with each new frame
        self.soundOn = False
        self._audio = bytearray()
        self._audioLock = threading.Lock()
        self._stream = None
        self._video = socket.create_server(("127.0.0.1", 0))
        self._sound = socket.create_server(("127.0.0.1", 0))
        threading.Thread(target=self._acceptLoop, args=(self._video, self._readVideo), daemon=True).start()
        threading.Thread(target=self._acceptLoop, args=(self._sound, self._readAudio), daemon=True).start()

    @property
    def hasSound(self) -> bool:
        return sounddevice is not None

    def ffmpegArgs(self, audioInput: int | None) -> list[str]:
        """Extra FFmpeg outputs that send the live copy here. audioInput = which FFmpeg input
        has the sound (None = no sound)."""
        vPort, aPort = self._video.getsockname()[1], self._sound.getsockname()[1]
        args = ["-map", "0:v",
                "-vf", f"scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=decrease,"
                       f"pad={WIDTH}:{HEIGHT}:(ow-iw)/2:(oh-ih)/2,format=bgra",
                "-f", "rawvideo", f"tcp://127.0.0.1:{vPort}?tcp_nodelay=1"]
        if audioInput is not None:
            args += ["-map", f"{audioInput}:a", "-ac", str(CHANNELS), "-ar", str(RATE),
                     "-f", "s16le", f"tcp://127.0.0.1:{aPort}?tcp_nodelay=1"]
        return args

    def setSound(self, on: bool):
        """Play the game sound only while the game window is open (so Discord hears it)."""
        self.soundOn = on
        with self._audioLock:
            self._audio.clear()
        if on and self._stream is None and sounddevice:
            try:
                self._stream = sounddevice.RawOutputStream(
                    samplerate=RATE, channels=CHANNELS, dtype="int16", latency="low",
                    callback=self._play)
                self._stream.start()
            except Exception:
                self._stream = None
        elif not on and self._stream is not None:
            self._stream.close()
            self._stream = None

    def close(self):
        self.setSound(False)
        for s in (self._video, self._sound):
            s.close()

    # ---- background threads ----

    def _acceptLoop(self, server, reader):
        # Each FFmpeg run connects again (e.g. trying the next resolution), so keep accepting.
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return  # closed
            threading.Thread(target=reader, args=(conn,), daemon=True).start()

    def _readVideo(self, conn):
        with conn:
            while True:
                buf = bytearray(FRAME_BYTES)
                view, got = memoryview(buf), 0
                while got < FRAME_BYTES:
                    n = conn.recv_into(view[got:])
                    if not n:
                        return  # FFmpeg stopped
                    got += n
                self.frame = bytes(buf)
                self.frameId += 1

    def _readAudio(self, conn):
        maxBytes = int(RATE * MAX_AUDIO_DELAY) * CHANNELS * 2
        with conn:
            while chunk := conn.recv(8192):
                if not self.soundOn:
                    continue  # still read it, or FFmpeg would stall
                with self._audioLock:
                    self._audio += chunk
                    extra = len(self._audio) - maxBytes
                    if extra > 0:
                        del self._audio[:extra - extra % 4]

    def _play(self, out, frames, timeInfo, status):
        want = len(out)
        with self._audioLock:
            data = bytes(self._audio[:want])
            del self._audio[:want]
        out[:len(data)] = data
        out[len(data):] = b"\0" * (want - len(data))  # silence if FFmpeg is behind
