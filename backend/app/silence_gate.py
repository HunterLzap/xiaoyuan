from collections import deque
from time import monotonic


class SilenceGate:
    def __init__(
        self,
        *,
        enabled: bool = True,
        rms_threshold: float = 120.0,
        hangover_frames: int = 24,
        preroll_frames: int = 4,
    ):
        self.enabled = enabled
        self.rms_threshold = rms_threshold
        self.hangover_frames = hangover_frames
        self._speaking = False
        self._hangover_left = 0
        self._preroll: deque[tuple[bytes, float]] = deque(maxlen=preroll_frames)
        self.dropped_frames = 0
        self.passed_frames = 0

    def process_timed(self, pcm: bytes, rms: float, captured_at: float | None = None) -> list[tuple[bytes, float]]:
        ts = monotonic() if captured_at is None else float(captured_at)
        if not self.enabled:
            self.passed_frames += 1
            return [(pcm, ts)]

        if rms >= self.rms_threshold:
            frames = [] if self._speaking else list(self._preroll)
            self._preroll.clear()
            frames.append((pcm, ts))
            self._speaking = True
            self._hangover_left = self.hangover_frames
            self.passed_frames += len(frames)
            return frames

        if self._speaking and self._hangover_left > 0:
            self._hangover_left -= 1
            if self._hangover_left == 0:
                self._speaking = False
            self.passed_frames += 1
            return [(pcm, ts)]

        self._preroll.append((pcm, ts))
        self.dropped_frames += 1
        return []

    def process(self, pcm: bytes, rms: float) -> list[bytes]:
        return [frame_pcm for frame_pcm, _ts in self.process_timed(pcm, rms)]

    def reset(self) -> None:
        self._speaking = False
        self._hangover_left = 0
        self._preroll.clear()
