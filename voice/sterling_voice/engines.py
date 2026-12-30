"""The three models: wake word (Vosk, tiny, always running), speech-to-text (faster-whisper, only after the
wake word) and text-to-speech (Kokoro). All run on the CPU, offline. Imported lazily so the pure parts of
the service can be tested without them."""
from __future__ import annotations

import json
import logging
import os
import time

import numpy as np

log = logging.getLogger("voice.engines")
MODELS = os.getenv("VOICE_MODELS", "/models")
DEFAULT_VOICE = "bm_daniel"


class Wake:
    """Listens for "Hey Sterling" with Vosk restricted to a tiny grammar. Cheap enough to run nonstop.
    It errs towards waking: speech-to-text then checks the wake word was really said."""

    # The other words are there to be heard instead of "sterling" when they, or something like them, are what was said.
    # On two hours of talk they take the wakes to check from 345 an hour to 65, and miss 1 real one in 126.
    GRAMMAR = ["hey sterling", "sterling", "hey", "[unk]", "darling", "starting", "still in", "string", "telling", "filling", "staring",
               "standing", "sterile", "during", "certainly", "the", "a", "and", "he", "they"]

    def __init__(self):
        from vosk import KaldiRecognizer, Model, SetLogLevel
        SetLogLevel(-1)
        self._model = Model(os.path.join(MODELS, "vosk"))
        self._make = lambda: KaldiRecognizer(self._model, 16000, json.dumps(self.GRAMMAR))
        self.rec = self._make()

    def reset(self) -> None:
        self.rec = self._make()

    def heard(self, frame: bytes) -> bool:
        if self.rec.AcceptWaveform(frame):
            text = json.loads(self.rec.Result()).get("text", "")
        else:
            text = json.loads(self.rec.PartialResult()).get("partial", "")
        if "sterling" in text:
            self.reset()
            return True
        return False


class Hearing:
    """faster-whisper. The prompt is only "Hey Sterling." so it spells the wake word right. Over music or noise
    Whisper can repeat its prompt as if heard, so the prompt holds no commands: a leaked "Hey Sterling" on its
    own is only a wake word, and a request still has to be really heard after it."""

    PROMPT = "Hey Sterling."

    def __init__(self):
        from faster_whisper import WhisperModel
        name = os.getenv("VOICE_STT_MODEL", "small.en")
        path = os.path.join(MODELS, "whisper", name)
        self.model = WhisperModel(path if os.path.isdir(path) else name, device="cpu", compute_type="int8",
                                  cpu_threads=int(os.getenv("VOICE_THREADS", str(os.cpu_count() or 4))),
                                  download_root=os.path.join(MODELS, "whisper"))

    def check(self, pcm16: bytes) -> str:
        """The words in a couple of seconds that may hold the wake word. The prompt stays: without it,
        far fewer real ones are heard over a TV (13 in 28, not 21). One quick try, as unclear audio otherwise costs it several."""
        audio = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        t = time.monotonic()
        segments, _ = self.model.transcribe(audio, language="en", beam_size=1, initial_prompt=self.PROMPT,
                                            condition_on_previous_text=False, vad_filter=False, without_timestamps=True, temperature=0.0, max_new_tokens=48)
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.8).strip()
        log.debug("checked in %.1f s", time.monotonic() - t)   # what other people and the TV say is never written down
        return text

    def transcribe(self, pcm16: bytes) -> str:
        audio = np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0
        t = time.monotonic()
        segments, _ = self.model.transcribe(audio, language="en", beam_size=1, initial_prompt=self.PROMPT,
                                            condition_on_previous_text=False, vad_filter=False,
                                            without_timestamps=True)
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.8).strip()
        log.info("heard %r in %.1f s (%.1f s of audio)", text, time.monotonic() - t, len(audio) / 16000)
        return text


def pick_voice(name: str, voices: list[str]) -> str:
    """The voice asked for, or the usual one if there's no such voice: a wrong name must never leave Sterling with none."""
    if name and name not in voices:
        log.warning("there's no voice called %r, so I'm using %s", name, DEFAULT_VOICE)
    return name if name in voices else DEFAULT_VOICE


class Voice:
    """Kokoro text-to-speech. VOICE_NAME picks the voice (British ones start bm_ or bf_)."""

    def __init__(self):
        from kokoro_onnx import Kokoro
        self.tts = Kokoro(os.path.join(MODELS, "kokoro", "kokoro-v1.0.int8.onnx"),
                          os.path.join(MODELS, "kokoro", "voices-v1.0.bin"))
        self.name = pick_voice(os.getenv("VOICE_NAME", ""), self.tts.get_voices())
        self.speed = float(os.getenv("VOICE_SPEED", "1.05"))

    def say(self, text: str) -> tuple[np.ndarray, int]:
        t = time.monotonic()
        samples, rate = self.tts.create(text, voice=self.name, speed=self.speed, lang="en-gb")
        log.info("made %.1f s of speech in %.1f s", len(samples) / rate, time.monotonic() - t)
        return samples, rate
