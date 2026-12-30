"""Sterling's voice: "Hey Sterling" on the Jabra speakerphone, the request sent to Sterling core as device
"voice", and the reply spoken back with Kokoro.

One thread listens (wake word, then the request); the asyncio side keeps the WebSocket to Sterling core
open and speaks whatever core asks it to: replies to George's spoken requests, answers to questions typed
on the wall, and reminders (not at night)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import re
import threading
import time
import urllib.parse

import numpy as np
import websockets

from .audio import FRAME_MS, RATE, Mic, Ring, Speaker, chime, loudness
from .listen import Endpointer
from .text import for_speech, said_wake, sentences, split_wake, worth_sending

log = logging.getLogger("voice")
FOLLOW_UPS = 3      # Sterling asked a question: listen again without the wake word, up to this many times
REPLY_WAIT = 60
NOISY = 0.75       # share of the two seconds before a wake that sounded like voices: music, TV, people talking
CHECK_MS = 600      # a little more audio to check the wake word in before showing anything
TAIL_MS = 800       # quiet after speech that means George has finished (was 1.2 s: felt slow)     # seconds to wait for Sterling core to start (and keep) answering


# Dictating the work journal: no wake word, each stretch of speech is written down. A longer pause than a request's
# ends a stretch (people pause to think), and a long one is cut so it reaches the screens while he's still talking.
JOT_TAIL = 1500
JOT_MAX = 30000

LEVEL_MS = 40       # how finely the wall is told how loud Sterling's voice is
HEARD_EVERY = 3     # frames of his voice (90 ms) between tellings of how loud it is
LISTEN_WITHIN = 3   # seconds a press of the talk button still counts, if Sterling was busy when it came

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")   # as text.sentences splits


class Final(str):
    """The finished reply, after the streamed pieces of it."""


class Service:
    def __init__(self, mic, speaker, wake, hearing, voice, is_speech, url: str):
        self.mic, self.speaker, self.wake, self.hearing, self.voice = mic, speaker, wake, hearing, voice
        self.is_speech, self.url = is_speech, url
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ws = None
        self.night = False
        self.replies: queue.Queue[str] = queue.Queue()   # the reply as it streams: pieces, then a Final
        self.awaiting = False
        self.journal = False           # a work journal entry is open: write down everything, no wake word
        self.talk = threading.Lock()   # one utterance at a time
        self.false_wakes = 0
        self.pressed = 0.0             # when the talk button on the wall was last pressed

    # ---------- talking to Sterling core ----------
    def send(self, msg: dict) -> bool:
        ws, loop = self.ws, self.loop
        if ws is None or loop is None:
            return False
        try:
            asyncio.run_coroutine_threadsafe(ws.send(json.dumps(msg)), loop).result(5)
            return True
        except Exception as e:
            log.warning("couldn't reach Sterling core: %s", e)
            return False

    def post(self, msg: dict) -> None:
        """Send without waiting: for what's only worth having now, such as how loud the voice is."""
        ws, loop = self.ws, self.loop
        if ws is None or loop is None:
            return

        async def go():
            try:
                await ws.send(json.dumps(msg))
            except Exception:
                pass   # the connection is going: connect_forever says so
        asyncio.run_coroutine_threadsafe(go(), loop)

    async def connect_forever(self) -> None:
        self.loop = asyncio.get_running_loop()
        while True:
            try:
                async with websockets.connect(self.url, ping_interval=20, max_size=2**22) as ws:
                    auth = json.loads(await ws.recv())
                    if not auth.get("ok"):
                        log.error("Sterling core refused the voice service (it must run on the box, or set VOICE_TOKEN to the PIN)")
                        await asyncio.sleep(30)
                        continue
                    self.ws = ws
                    log.info("connected to Sterling core")
                    async for raw in ws:
                        self.on_message(json.loads(raw))
            except (OSError, websockets.WebSocketException) as e:
                log.info("Sterling core not reachable (%s); retrying", e)
            finally:
                self.ws = None
                if self.awaiting:  # the reply to a spoken request won't come on a new connection
                    self.replies.put(Final("Sorry, I lost track of that one."))
            await asyncio.sleep(3)

    def on_message(self, m: dict) -> None:
        t = m.get("t")
        if t == "state":
            self.night = bool(m.get("night"))
        elif t == "delta" and self.awaiting:     # Claude's reply as it's written: speak it sentence by sentence
            self.replies.put(m.get("text", ""))
        elif t == "msg" and m.get("role") == "sterling":
            if self.awaiting:
                self.replies.put(Final(m.get("text", "")))
            elif m.get("speak"):
                self.speak_later(m.get("text", ""))
        elif t == "speak":                       # an answer to a question typed on the wall
            self.speak_later(m.get("text", ""))
        elif t == "mic":                         # "mute Jabra" / "unmute Jabra"
            self.mic.set_off(bool(m.get("muted")))
            log.info("microphone %s", "muted" if m.get("muted") else "on")
        elif t == "voice_volume":                # "voice volume 40": only Sterling's speech, never the music
            try:
                self.speaker.volume = max(0, min(100, int(m.get("percent", 100)))) / 100
            except (TypeError, ValueError):
                return
            log.info("voice volume %d%%", round(self.speaker.volume * 100))
        elif t == "reminder" and not self.night:
            self.speak_later(f"Reminder: {m.get('text', '')}")
        elif t == "listen":                      # the talk button on the wall
            self.pressed = time.monotonic()
        elif t == "journal":                     # "start my work journal" / "end journal"
            self.journal = bool(m.get("on"))
            log.info("work journal %s", "open: writing down everything" if self.journal else "closed")

    def speak_later(self, text: str) -> None:
        threading.Thread(target=self.speak, args=(text,), daemon=True).start()

    # ---------- speaking ----------
    def speak(self, text: str) -> None:
        self.say_all(sentences(text))

    def say_all(self, parts) -> bool:
        """Speak each sentence `parts` yields (it may still be arriving). The next sentence is made while the
        one before plays, so there are no gaps between them. The mic is deaf from the first word to the last.
        False if there was nothing to say."""
        with self.talk:
            started = False
            ready: queue.Queue = queue.Queue(maxsize=3)

            def player():
                for pcm, rate in iter(ready.get, None):
                    try:
                        if self.speaker.volume > 0:
                            self.post({"t": "level", "ms": LEVEL_MS, "v": loudness(pcm, rate, LEVEL_MS)})   # as it starts to play
                        self.speaker.play(pcm, rate)
                    except Exception:
                        log.exception("couldn't play")
            th = threading.Thread(target=player, name="play", daemon=True)
            try:
                for part in parts:
                    part = for_speech(part)
                    if not part:
                        continue
                    try:
                        pcm, rate = self.voice.say(part)
                    except Exception:
                        log.exception("couldn't speak %r", part)
                        continue
                    if not started:
                        started = True
                        self.mic.mute(True)
                        self.send({"t": "mode", "mode": "speaking"})
                        th.start()
                    ready.put((pcm, rate))
            finally:
                if started:
                    ready.put(None)
                    th.join()
                    self.mic.mute(False)
                    self.send({"t": "mode", "mode": "idle"})
            return started

    def streamed_reply(self, done: list[str]):
        """Sentences of Sterling's reply as they stream in. The finished reply ends up in done[0]."""
        buf, streamed = "", False
        while True:
            try:
                item = self.replies.get(timeout=REPLY_WAIT)
            except queue.Empty:
                log.warning("no reply from Sterling core")
                done.append("Sorry, I lost track of that one.")
                yield done[0]
                return
            if isinstance(item, Final):
                done.append(str(item))
                rest = buf if streamed else str(item)
                yield from sentences(rest)
                return
            streamed = True
            buf += item
            ends = list(SENTENCE_END.finditer(buf))
            if ends:                # everything before the last sentence break is complete
                yield from sentences(buf[:ends[-1].start()])
                buf = buf[ends[-1].end():]

    def ding(self) -> None:
        """The listening chime, unless something is already playing."""
        def go():
            if self.talk.acquire(blocking=False):
                try:
                    self.speaker.play(chime(), 24000)
                finally:
                    self.talk.release()
        threading.Thread(target=go, daemon=True).start()

    # ---------- listening ----------
    def capture(self, ep: Endpointer, frames: list[bytes] = (), show: bool = False) -> tuple[str, bytes]:
        """Run frames (any already heard, then the microphone) through the endpointer until it decides.
        show: the wall sees how loud he is meanwhile, so he can tell he's being heard."""
        for f in frames:
            if (end := ep.feed(f)) is not None:
                return end, b"".join(ep.frames)
        n = 0
        while True:
            f = self.mic.read(timeout=2.0)
            if f is None:
                return "nothing", b""
            n += 1
            if show and n % HEARD_EVERY == 0:
                self.post({"t": "heard", "v": loudness(np.frombuffer(f, np.int16), RATE, FRAME_MS)[0]})
            if (end := ep.feed(f)) is not None:
                return end, b"".join(ep.frames)

    def listen_forever(self) -> None:
        ring = Ring(2.0)
        log.info("waiting for \"Hey Sterling\"")
        while True:
            if self.journal:
                try:
                    self.jot()
                except Exception:
                    log.exception("journal dictation failed")
                self.wake.reset()
                continue
            f = self.mic.read()
            if f is None:
                continue
            if self.pressed:
                asked, self.pressed = time.monotonic() - self.pressed < LISTEN_WITHIN, 0.0
                if asked:
                    self.take_request()
                    ring.take()
                    self.wake.reset()
                    continue
            ring.add(f)
            if self.wake.heard(f):
                try:
                    self.turn(ring.take())
                except Exception:
                    log.exception("voice turn failed")
                    self.send({"t": "mode", "mode": "idle"})
                self.wake.reset()

    def take_request(self) -> None:
        """The talk button: the same as hearing "Hey Sterling", without the words."""
        try:
            self.send({"t": "mode", "mode": "listening"})
            self.ding()
            request = self.hear_request()
            if request is None:
                self.send({"t": "mode", "mode": "idle"})
            else:
                self.ask(request)
        except Exception:
            log.exception("voice turn failed")
            self.send({"t": "mode", "mode": "idle"})

    def turn(self, before: list[bytes]) -> None:
        """The wake word was (probably) just said. `before` is the last two seconds, which hold it."""
        if self.ws is None:
            log.warning("woke, but Sterling core isn't connected")
            return
        heard: list[bytes] = []
        # Vosk wakes on TV, songs and talk all the time (over a hundred times an hour). Nothing is shown, chimed or recorded
        # until Whisper has heard "Hey Sterling" too. He can carry on talking meanwhile: the microphone's queue keeps it.
        for _ in range(CHECK_MS // FRAME_MS):
            f = self.mic.read(timeout=1.0)
            if f is not None:
                heard.append(f)
        if not said_wake(self.hearing.check(b"".join(before + heard))):
            self.false_wakes += 1
            log.info("false wake (%d since starting)", self.false_wakes)
            return
        self.send({"t": "mode", "mode": "listening"})
        self.ding()
        # The wake word ends `before`, which may start with silence: keep it as audio, but only let live audio
        # decide when George has finished (a quiet start used to end the recording at once).
        end, audio = self.capture(Endpointer(self.is_speech, started=True, tail_ms=TAIL_MS), heard, show=True)
        audio = b"".join(before) + audio
        found, request = split_wake(self.words(audio)) if audio else (False, "")
        if not found:  # Vosk woke on something that wasn't "Sterling" (a TV, "darling"...)
            log.info("false wake")
            self.send({"t": "mode", "mode": "idle"})
            return
        if not worth_sending(request):  # just "Hey Sterling": wait for the request itself
            self.send({"t": "mode", "mode": "listening"})
            request = self.hear_request()
            if request is None:
                self.send({"t": "mode", "mode": "idle"})
                return
        self.ask(request, follow=not self.noisy(before))

    def jot(self) -> None:
        """One stretch of the work journal: wait for speech, write it down, send it. Core adds it to the entry,
        or ends the entry if it was "end journal" (and then says so, and turns this off)."""
        end, audio = self.capture(Endpointer(self.is_speech, tail_ms=JOT_TAIL, max_ms=JOT_MAX))
        if end == "nothing" or not audio or not self.journal:
            return
        text = self.hearing.transcribe(audio).strip()
        if worth_sending(text):
            self.send({"t": "say", "text": text})

    def noisy(self, before: list[bytes]) -> bool:
        """Was the room full of voices (music, TV) before the wake? Measured against the full two seconds."""
        full = int(2000 / FRAME_MS)
        return sum(1 for f in before if self.is_speech(f)) >= NOISY * full

    def hear_request(self, wait_ms: int = 6000) -> str | None:
        end, audio = self.capture(Endpointer(self.is_speech, wait_ms=wait_ms), show=True)
        if end == "nothing":
            return None
        text = self.words(audio)
        return text if worth_sending(text) else None

    def words(self, audio: bytes) -> str:
        """What he said. It takes every core for a second or two, so the wall is told to hold still meanwhile."""
        self.post({"t": "hush"})
        return self.hearing.transcribe(audio)

    def ask(self, text: str, follow: bool = True) -> None:
        """follow: if Sterling asks something back, listen for the answer without the wake word. Not over music or the TV,
        which would answer for him: he says "Hey Sterling" again."""
        for _ in range(1 + FOLLOW_UPS):
            while not self.replies.empty():
                self.replies.get_nowait()
            self.awaiting = True
            done: list[str] = []
            try:
                if not self.send({"t": "say", "text": text}):
                    return
                if not self.say_all(self.streamed_reply(done)):   # "show me the music": the screen moving was the answer
                    self.send({"t": "mode", "mode": "idle"})
            finally:
                self.awaiting = False
            reply = done[0] if done else ""
            if not reply.rstrip().endswith("?"):
                return
            if not follow:
                self.send({"t": "mode", "mode": "idle"})
                return
            self.send({"t": "mode", "mode": "listening"})
            self.ding()
            nxt = self.hear_request()
            if nxt is None:
                self.send({"t": "mode", "mode": "idle"})
                return
            text = nxt


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    import webrtcvad
    from .engines import Hearing, Voice, Wake

    card = os.getenv("VOICE_CARD", "Jabra")
    # Where Sterling speaks: the speakerphone itself, or an ALSA device such as "soundbar". The speakerphone's
    # echo cancelling can't hear another speaker, so the mic stays deaf a little longer after speech then.
    out = os.getenv("VOICE_OUT", "").strip() or None
    if out and out.lower() == "jabra":   # the speakerphone itself, the same as leaving it empty
        out = None
    core = os.getenv("VOICE_CORE", "ws://127.0.0.1:8000/ws")
    # On the box itself core lets the voice service in without the PIN (and a token in the URL would be logged).
    q = {"device": "voice"} | ({"token": os.environ["VOICE_TOKEN"]} if os.getenv("VOICE_TOKEN") else {})
    url = f"{core}?" + urllib.parse.urlencode(q)
    t = time.monotonic()
    wake, hearing, voice = Wake(), Hearing(), Voice()
    log.info("models loaded in %.0f s", time.monotonic() - t)
    vad = webrtcvad.Vad(int(os.getenv("VOICE_VAD", "3")))
    svc = Service(Mic(card, tail=0.8 if out else 0.35), Speaker(card, out), wake, hearing, voice, lambda f: vad.is_speech(f, 16000), url)
    voice.say("Ready.")  # warm up so the first real reply isn't slow
    threading.Thread(target=svc.listen_forever, name="listen", daemon=True).start()
    asyncio.run(svc.connect_forever())


if __name__ == "__main__":
    main()
