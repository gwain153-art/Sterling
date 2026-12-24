"""Sound in and out through ALSA (arecord/aplay), so there is no PortAudio or PulseAudio in the container.

The speakerphone is found by name in /proc/asound/cards every time it is opened, so it keeps working if
the card number changes after a reboot or a replug."""
from __future__ import annotations

import collections
import logging
import os
import queue
import re
import subprocess
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("voice.audio")

RATE = 16000                    # what the wake word and speech-to-text models expect
FRAME_MS = 30                   # webrtcvad accepts 10, 20 or 30 ms
FRAME_SAMPLES = RATE * FRAME_MS // 1000
FRAME_BYTES = FRAME_SAMPLES * 2


def loudness(pcm: np.ndarray, rate: int, ms: int) -> list[int]:
    """How loud each ms of a sound is, 0 to 100, for the wall to move with. Ears hear ratios, so it goes by decibels:
    a whisper near 0, a raised voice near 100."""
    x = pcm.astype(np.float32) / 32768 if pcm.dtype == np.int16 else pcm.astype(np.float32)
    n = max(1, rate * ms // 1000)
    x = np.pad(x, (0, -len(x) % n)).reshape(-1, n)
    db = 10 * np.log10(np.mean(x * x, axis=1) + 1e-9)
    return [int(v) for v in np.clip((db + 46) / 32 * 100, 0, 100).round()]


def parse_cards(text: str) -> list[tuple[int, str]]:
    """/proc/asound/cards -> [(index, description)]."""
    out = []
    for line in text.splitlines():
        m = re.match(r"\s*(\d+)\s+\[[^\]]*\]:\s*(.+)", line)
        if m:
            out.append((int(m.group(1)), m.group(2).strip()))
    return out


def find_card(want: str) -> int | None:
    """`want` is a card number, or part of its name (case ignored), e.g. "Jabra"."""
    if want.strip().isdigit():
        return int(want)
    try:
        cards = parse_cards(Path(os.getenv("VOICE_ASOUND", "/host/asound"), "cards").read_text())
    except OSError:
        return None
    for idx, desc in cards:
        if want.lower() in desc.lower():
            return idx
    return None


def capture_switch(card: str, on: bool) -> bool:
    """The card's own microphone switch (amixer's "Mic" capture), so the Jabra itself is muted too where it
    allows it. Best effort: Sterling stops listening either way."""
    idx = find_card(card)
    if idx is None:
        return False
    try:
        r = subprocess.run(["amixer", "-q", "-c", str(idx), "sset", "Mic", "cap" if on else "nocap"],
                           capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("couldn't switch the microphone: %s", e)
        return False
    if r.returncode:
        log.warning("couldn't switch the microphone: %s", r.stderr.decode(errors="replace").strip())
    return r.returncode == 0


class Mic:
    """Reads the microphone on a thread into a queue of 30 ms frames (16-bit mono bytes).
    While muted (Sterling is talking) frames are thrown away, so it never hears itself.
    While George has turned it off ("mute Jabra") every frame is thrown away until he turns it on again."""

    def __init__(self, card: str, tail: float = 0.35):
        self.card, self.tail = card, tail
        self.frames: queue.Queue[bytes] = queue.Queue(maxsize=400)
        self.muted_until = 0.0
        self.off = False
        self._stop = False
        threading.Thread(target=self._run, name="mic", daemon=True).start()

    def mute(self, on: bool) -> None:
        """`tail`: how long to stay deaf after speech ends, for the echo to die away."""
        self.muted_until = float("inf") if on else time.monotonic() + self.tail

    def set_off(self, off: bool) -> None:
        """George muted (or unmuted) the Jabra's microphone."""
        self.off = off
        if off:
            self.flush()
        capture_switch(self.card, not off)

    def _run(self) -> None:
        while not self._stop:
            idx = find_card(self.card)
            if idx is None:
                log.warning("no sound card matching %r; retrying in 5 s", self.card)
                time.sleep(5)
                continue
            cmd = ["arecord", "-q", "-D", f"plughw:{idx},0", "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-t", "raw"]
            log.info("listening on card %d", idx)
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                while True:
                    chunk = proc.stdout.read(FRAME_BYTES)
                    if len(chunk) < FRAME_BYTES:
                        break
                    if self.off or time.monotonic() < self.muted_until:
                        continue
                    try:
                        self.frames.put_nowait(chunk)
                    except queue.Full:  # the listener fell behind (e.g. while transcribing): drop the oldest
                        try:
                            self.frames.get_nowait()
                        except queue.Empty:
                            pass
                        self.frames.put_nowait(chunk)
            finally:
                proc.kill()
                err = proc.stderr.read().decode(errors="replace").strip()
                log.warning("microphone stopped%s; reopening", f": {err}" if err else "")
                time.sleep(2)

    def flush(self) -> None:
        while True:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                return

    def read(self, timeout: float = 1.0) -> bytes | None:
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return None


class Ring:
    """The last few seconds of frames, so a request said in one breath with "Hey Sterling" isn't lost."""

    def __init__(self, seconds: float):
        self.buf: collections.deque[bytes] = collections.deque(maxlen=int(seconds * 1000 / FRAME_MS))

    def add(self, frame: bytes) -> None:
        self.buf.append(frame)

    def take(self) -> list[bytes]:
        out = list(self.buf)
        self.buf.clear()
        return out


class Speaker:
    """Plays 16-bit mono PCM through the speakerphone, or through `device` (an ALSA device name such as
    "soundbar", from /etc/asound.conf) when one is given. One sound at a time.
    `volume` (0-1) is Sterling's own voice level: a gain on what it plays, so the music's volume never moves.
    Ears hear loudness on a log scale, so the gain is volume squared: 40% plays at 0.16 (-16 dB), 10% at
    0.01 (-40 dB, properly quiet) and 1% at 0.0001, instead of a straight line where 1% was only -40 dB."""

    def __init__(self, card: str, device: str | None = None):
        self.card, self.device = card, device
        self.lock = threading.Lock()
        self.volume = 1.0

    def pcm_bytes(self, pcm: np.ndarray) -> bytes:
        """16-bit PCM at the voice volume."""
        x = pcm.astype(np.float32) / 32768 if pcm.dtype == np.int16 else pcm
        return (np.clip(x * self.volume ** 2, -1.0, 1.0) * 32767).astype("<i2").tobytes()

    def play(self, pcm: np.ndarray, rate: int) -> None:
        if self.device:
            dev = self.device
        elif (idx := find_card(self.card)) is not None:
            dev = f"plughw:{idx},0"
        else:
            log.warning("no sound card matching %r; can't speak", self.card)
            return
        data = self.pcm_bytes(pcm)
        cmd = ["aplay", "-q", "-D", dev, "-f", "S16_LE", "-r", str(rate), "-c", "1", "-t", "raw"]
        r = subprocess.run(cmd, input=data, capture_output=True)
        if r.returncode:
            log.warning("aplay failed: %s", r.stderr.decode(errors="replace").strip())


def chime(rate: int = 24000) -> np.ndarray:
    """A soft two-note "I'm listening" chime."""
    out = []
    for freq, ms in ((880, 70), (1320, 90)):
        t = np.arange(int(rate * ms / 1000)) / rate
        env = np.minimum(1, np.minimum(t, t[-1] - t) / 0.01)
        out.append(0.18 * np.sin(2 * np.pi * freq * t) * env)
    return np.concatenate(out).astype(np.float32)
