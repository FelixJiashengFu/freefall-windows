"""Push-to-Talk 24 kHz mono PCM16 audio capture for Freefall Windows."""

from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)


class PushToTalkRecorder:
    """Captures 24 kHz mono int16 PCM matching `protocol/freefall-protocol.v1.json`."""

    SAMPLE_RATE = 24000
    CHANNELS = 1

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: list[bytes] = []
        self._stream = None
        self._recording = False

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def start(self) -> None:
        try:
            import sounddevice as sd
        except Exception as exc:
            raise RuntimeError(f"sounddevice not available: {exc}") from exc

        with self._lock:
            if self._recording:
                return
            self._chunks = []

        def callback(indata, _frames, _time_info, _status) -> None:
            with self._lock:
                if self._recording:
                    self._chunks.append(bytes(indata))

        stream = sd.RawInputStream(
            samplerate=self.SAMPLE_RATE,
            channels=self.CHANNELS,
            dtype="int16",
            blocksize=960,
            callback=callback,
        )
        with self._lock:
            if self._recording:
                try:
                    stream.close()
                except Exception as exc:
                    log.debug("Failed closing duplicate audio stream: %s", exc)
                return
            self._stream = stream
            self._recording = True
        try:
            stream.start()
        except BaseException:
            with self._lock:
                if self._stream is stream:
                    self._stream = None
                    self._recording = False
                    self._chunks = []
            try:
                stream.close()
            except Exception as exc:
                log.debug("Failed closing audio stream after start error: %s", exc)
            raise

    def stop(self) -> bytes:
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            data = b"".join(self._chunks)
            self._chunks = []
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:
                log.debug("Failed closing audio stream: %s", exc)
        return data
