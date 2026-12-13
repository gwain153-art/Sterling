"""Deciding when George has finished speaking, from a per-frame "is this speech?" answer (webrtcvad)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .audio import FRAME_MS


@dataclass
class Endpointer:
    """Feed it 30 ms frames. It says when the request is over:
    - "done": speech, then `tail_ms` of quiet;
    - "nothing": no speech within `wait_ms` of starting;
    - "full": `max_ms` of audio, whatever is happening.
    `started` is True when listening began mid-sentence (straight after the wake word)."""
    is_speech: Callable[[bytes], bool]
    started: bool = False
    tail_ms: int = 900
    wait_ms: int = 5000
    max_ms: int = 10000           # requests are short; with music on, the quiet tail may never come
    start_frames: int = 3          # this many speech frames in a row count as starting to talk
    frames: list[bytes] = field(default_factory=list)
    _run: int = 0
    _quiet: int = 0

    def feed(self, frame: bytes) -> str | None:
        self.frames.append(frame)
        speech = self.is_speech(frame)
        elapsed = len(self.frames) * FRAME_MS
        if not self.started:
            self._run = self._run + 1 if speech else 0
            if self._run >= self.start_frames:
                self.started = True
            elif elapsed >= self.wait_ms:
                return "nothing"
        else:
            self._quiet = 0 if speech else self._quiet + 1
            if self._quiet * FRAME_MS >= self.tail_ms:
                return "done"
        if elapsed >= self.max_ms:
            return "full" if self.started else "nothing"
        return None
