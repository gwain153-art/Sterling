import queue
import time

import numpy as np
import pytest

from sterling_voice.audio import FRAME_BYTES, chime, loudness, parse_cards
from sterling_voice.listen import Endpointer
from sterling_voice.main import Service
from sterling_voice.text import for_speech, said_wake, sentences, split_wake, worth_sending

SPEECH, QUIET = b"S" * FRAME_BYTES, b"q" * FRAME_BYTES
is_speech = lambda f: f[:1] == b"S"


# ---------- text ----------
@pytest.mark.parametrize("heard,want", [
    ("Hey Sterling, turn the lights off.", (True, "turn the lights off")),
    ("Hey, Stirling. What's the time?", (True, "What's the time?")),
    ("Sterling?", (True, "")),
    ("Okay hey Sterling pause", (True, "pause")),
    ("Starling, lights to 30%.", (True, "lights to 30%")),
    ("I bought sterling silver.", (False, "I bought sterling silver.")),
    ("I think the starling is darling.", (False, "I think the starling is darling.")),
    ("anyway, that's that. Hey Sterling, lights off.", (True, "lights off")),
    ("He's filling. Lights off.", (True, "Lights off")),
    ("He's still in, lights off.", (True, "lights off")),
    ("It's fine, come back later.", (False, "It's fine, come back later.")),
    ("Change the lights to blue.", (False, "Change the lights to blue.")),
    ("The weather is nice today Sterling", (False, "The weather is nice today Sterling")),
    ("", (False, "")),
])
def test_split_wake(heard, want):
    assert split_wake(heard) == want


def test_worth_sending_drops_whisper_noise():
    assert not worth_sending("Thank you.") and not worth_sending(" you ") and not worth_sending("")
    assert worth_sending("lights off") and worth_sending("Thank you, that's all for tonight")


def test_for_speech_and_sentences():
    assert for_speech("**Heating** at 21°C, lamp at 30%. See https://x.y/z") == \
        "Heating at 21 degrees, lamp at 30 percent. See a link"
    assert sentences("Done. The lamp is off! Anything else? ok") == ["Done.", "The lamp is off!", "Anything else? ok"]


# ---------- audio ----------
def test_parse_cards_finds_the_jabra():
    text = (" 0 [PCH            ]: HDA-Intel - HDA Intel PCH\n                      HDA Intel PCH at 0x6\n"
            " 1 [USB            ]: USB-Audio - Jabra SPEAK 510 USB\n                      Jabra SPEAK 510 USB at usb\n")
    assert parse_cards(text) == [(0, "HDA-Intel - HDA Intel PCH"), (1, "USB-Audio - Jabra SPEAK 510 USB")]


def test_chime_is_short_and_quiet():
    c = chime()
    assert 0.1 < len(c) / 24000 < 0.3 and np.abs(c).max() < 0.25


# ---------- endpointing ----------
def feed(ep, frames):
    for i, f in enumerate(frames):
        if (r := ep.feed(f)) is not None:
            return r, i + 1
    return None, len(frames)


def test_done_after_quiet_tail():
    ep = Endpointer(is_speech, tail_ms=300)
    assert feed(ep, [QUIET] * 5 + [SPEECH] * 10 + [QUIET] * 20) == ("done", 25)


def test_nothing_when_no_one_speaks():
    assert feed(Endpointer(is_speech, wait_ms=600), [QUIET] * 50) == ("nothing", 20)
    assert feed(Endpointer(is_speech, wait_ms=600), [SPEECH, QUIET] * 50)[0] == "nothing"  # blips aren't talking


def test_already_started_ends_on_quiet_and_caps_length():
    assert feed(Endpointer(is_speech, started=True, tail_ms=300), [QUIET] * 10) == ("done", 10)
    assert feed(Endpointer(is_speech, started=True, max_ms=900), [SPEECH] * 50) == ("full", 30)


# ---------- the service, with fakes for the models, the Jabra and Sterling core ----------
class FakeMic:
    def __init__(self, frames=()):
        self.q, self.muted = queue.Queue(), []
        for f in frames:
            self.q.put(f)
    def read(self, timeout=1.0):
        try:
            return self.q.get_nowait()
        except queue.Empty:
            return None
    def mute(self, on, tail=0.35): self.muted.append(on)
    def set_off(self, off): self.off = off


class FakeSpeaker:
    def __init__(self): self.played, self.volume = [], 1.0
    def play(self, pcm, rate): self.played.append(len(pcm))


class FakeVoice:
    def __init__(self): self.said = []
    def say(self, text):
        self.said.append(text)
        return np.zeros(10, dtype=np.float32), 24000


class FakeHearing:
    """check: what the silent check of the wake word hears. By default it hears it."""
    def __init__(self, *texts, check="Hey Sterling."): self.texts, self.checked, self.said = list(texts), 0, check
    def check(self, pcm):
        self.checked += 1
        return self.said
    def transcribe(self, pcm): return self.texts.pop(0)


def make(hearing, mic_frames=(), replies=()):
    svc = Service(FakeMic(mic_frames), FakeSpeaker(), None, hearing, FakeVoice(), is_speech, "ws://x")
    svc.ws = object()
    sent, replies = [], list(replies)
    def send(msg):
        sent.append(msg)
        if msg["t"] == "say":  # Sterling core answers
            svc.on_message({"t": "msg", "role": "user", "text": msg["text"]})
            svc.on_message({"t": "msg", "role": "sterling", "text": replies.pop(0), "speak": True})
        return True
    svc.send = send
    svc.ding = lambda: sent.append({"t": "ding"})
    return svc, sent


def test_one_breath_request_is_sent_and_reply_spoken():
    svc, sent = make(FakeHearing("Hey Sterling, lights off."), [QUIET] * 40, ["Bedroom light off."])
    svc.turn([SPEECH] * 20)
    assert {"t": "say", "text": "lights off"} in sent
    assert svc.voice.said == ["Bedroom light off."]
    assert svc.mic.muted == [True, False]  # never hears itself
    modes = [m["mode"] for m in sent if m["t"] == "mode"]
    assert modes == ["listening", "speaking", "idle"]


def test_work_journal_writes_down_what_it_hears_without_the_wake_word():
    svc, _ = make(FakeHearing("Handover went fine, two new starters on the ward."), [SPEECH] * 10 + [QUIET] * 60)
    sent = []
    svc.send = lambda m: sent.append(m) or True
    svc.on_message({"t": "journal", "on": True})
    assert svc.journal
    svc.jot()
    assert sent == [{"t": "say", "text": "Handover went fine, two new starters on the ward."}]
    assert svc.voice.said == [] and svc.mic.muted == []   # written down, nothing said back
    svc.on_message({"t": "journal", "on": False})
    assert not svc.journal


def test_work_journal_skips_silence_and_whisper_noise():
    svc, _ = make(FakeHearing("Thank you."), [SPEECH] * 10 + [QUIET] * 60)
    sent = []
    svc.send = lambda m: sent.append(m) or True
    svc.journal = True
    svc.jot()      # "Thank you." heard in noise
    svc.jot()      # nothing left: no one spoke
    assert sent == []


def test_core_mutes_and_unmutes_the_jabra_mic():
    svc, _ = make(FakeHearing())
    svc.on_message({"t": "mic", "muted": True})
    assert svc.mic.off is True
    svc.on_message({"t": "mic", "muted": False})
    assert svc.mic.off is False


def test_speaks_through_the_desktops_mixer_and_falls_back_to_alsa(monkeypatch):
    from types import SimpleNamespace
    from sterling_voice import audio
    sinks = "56\talsa_output.pci-0000.analog-stereo\tPipeWire\n58\talsa_output.usb-0b0e_Jabra_SPEAK_510.analog-stereo\tPipeWire\n"
    assert audio.pick_sink(sinks, "jabra") == "alsa_output.usb-0b0e_Jabra_SPEAK_510.analog-stereo"
    assert audio.pick_sink(sinks, "Sonos") is None and audio.pick_sink("", "Jabra") is None
    ran, code = [], 0
    def run(cmd, **kw):
        ran.append(cmd[0])
        return SimpleNamespace(returncode=code if cmd[0] == "paplay" else 0, stdout=b"", stderr=b"")
    monkeypatch.setattr(audio.subprocess, "run", run)
    monkeypatch.setattr(audio, "find_card", lambda want: 1)
    monkeypatch.setattr(audio, "desktop_sink", lambda card: ({}, "jabra"))
    quiet = np.zeros(10, dtype=np.float32)
    audio.Speaker("Jabra").play(quiet, 24000)
    assert ran == ["paplay"]                  # once, not twice
    ran.clear(); code = 1
    audio.Speaker("Jabra").play(quiet, 24000)
    assert ran == ["paplay", "aplay"]         # the mixer refused: straight to the card
    ran.clear()
    audio.Speaker("Jabra", "soundbar").play(quiet, 24000)
    assert ran == ["aplay"]                   # the soundbar has its own mixer
    monkeypatch.setattr(audio, "desktop_sink", lambda card: None)
    ran.clear()
    audio.Speaker("Jabra").play(quiet, 24000)
    assert ran == ["aplay"]                   # nobody logged in to the desktop


def test_voice_volume_turns_only_sterlings_speech_down():
    from sterling_voice.audio import Speaker
    svc, _ = make(FakeHearing())
    svc.speaker = Speaker("Jabra", "soundbar")
    loud = np.full(4, 0.8, dtype=np.float32)
    full = np.frombuffer(svc.speaker.pcm_bytes(loud), "<i2")
    svc.on_message({"t": "voice_volume", "percent": 40})
    assert svc.speaker.volume == 0.4
    quiet = np.frombuffer(svc.speaker.pcm_bytes(loud), "<i2")
    assert abs(int(quiet[0]) - round(int(full[0]) * 0.16)) <= 1       # 40% sounds like 40%: gain 0.4 squared
    assert np.frombuffer(svc.speaker.pcm_bytes(np.full(2, 20000, np.int16)), "<i2")[0] in range(3190, 3210)
    svc.on_message({"t": "voice_volume", "percent": 10})
    assert abs(np.frombuffer(svc.speaker.pcm_bytes(loud), "<i2")[0] - round(int(full[0]) * 0.01)) <= 1
    svc.on_message({"t": "voice_volume", "percent": 1})                # 1% is genuinely near-silent
    assert abs(int(np.frombuffer(svc.speaker.pcm_bytes(loud), "<i2")[0])) <= 3
    svc.on_message({"t": "voice_volume", "percent": "nonsense"})
    svc.on_message({"t": "voice_volume", "percent": 250})
    assert svc.speaker.volume == 1.0


def test_muted_mic_drops_every_frame(monkeypatch):
    import sterling_voice.audio as audio
    switched = []
    monkeypatch.setattr(audio.Mic, "_run", lambda self: None)   # no arecord
    monkeypatch.setattr(audio, "capture_switch", lambda card, on: switched.append(on))
    mic = audio.Mic("Jabra")
    mic.frames.put(SPEECH)
    mic.set_off(True)
    assert mic.off and mic.read(timeout=0) is None and switched == [False]
    mic.set_off(False)
    assert not mic.off and switched == [False, True]


def test_false_wake_sends_nothing():
    """Even in a quiet room: nothing shows, chimes, is recorded or is sent."""
    svc, sent = make(FakeHearing(check="It's fine, come back later."), [QUIET] * 40)
    svc.turn([SPEECH] * 20)
    assert sent == [] and svc.voice.said == [] and svc.false_wakes == 1


def test_wake_word_alone_then_request():
    frames = [QUIET] * 40 + [SPEECH] * 20 + [QUIET] * 40
    svc, sent = make(FakeHearing("Hey Sterling.", "What's the time?"), frames, ["It's 21:04."])
    svc.turn([SPEECH] * 20)
    assert {"t": "say", "text": "What's the time?"} in sent and svc.voice.said == ["It's 21:04."]


def test_wake_word_alone_then_silence_gives_up():
    svc, sent = make(FakeHearing("Hey Sterling."), [QUIET] * 300)
    svc.turn([SPEECH] * 20)
    assert not any(m["t"] == "say" for m in sent) and sent[-1] == {"t": "mode", "mode": "idle"}


def test_question_back_listens_without_wake_word():
    frames = [QUIET] * 40 + [SPEECH] * 20 + [QUIET] * 40
    svc, sent = make(FakeHearing("Sterling, set the lights to a colour", "Purple please."), frames,
                     ["Which colour?", "Bedroom light purple."])
    svc.turn([SPEECH] * 20)
    says = [m["text"] for m in sent if m["t"] == "say"]
    assert says == ["set the lights to a colour", "Purple please."]
    assert svc.voice.said == ["Which colour?", "Bedroom light purple."]


def test_spoken_messages_from_core():
    svc, _ = make(FakeHearing())
    svc.speak_later = svc.speak  # run inline
    svc.on_message({"t": "speak", "text": "Lamp at **30%**."})
    svc.on_message({"t": "msg", "role": "sterling", "text": "phone reply", "speak": False})
    svc.on_message({"t": "reminder", "text": "stretch"})
    svc.on_message({"t": "state", "night": True})
    svc.on_message({"t": "reminder", "text": "quiet at night"})
    assert svc.voice.said == ["Lamp at 30 percent.", "Reminder: stretch"]


def test_quiet_before_the_wake_word_doesnt_end_the_recording():
    """The two seconds kept before the wake word can start with silence. Only live audio decides the end."""
    frames = [SPEECH] * 30 + [QUIET] * 60   # the request, then a pause
    svc, sent = make(FakeHearing("Hey Sterling, lights off."), frames, ["Bedroom light off."])
    heard = []
    real = svc.hearing.transcribe
    svc.hearing.transcribe = lambda pcm: heard.append(len(pcm)) or real(pcm)
    svc.turn([QUIET] * 50 + [SPEECH] * 15)
    assert heard and heard[0] >= (50 + 15 + 30) * FRAME_BYTES  # the before-audio plus the whole request
    assert {"t": "say", "text": "lights off"} in sent


def test_streamed_reply_is_spoken_sentence_by_sentence_as_it_arrives():
    svc, sent = make(FakeHearing("Hey Sterling, what's on tomorrow?"), [QUIET] * 40)
    pieces = ["You've got the dentist at ni", "ne. Then work until five. ", "Anything e", "lse?"]
    def send(msg):
        sent.append(msg)
        if msg["t"] == "say":
            for p in pieces:
                svc.on_message({"t": "delta", "text": p})
            svc.on_message({"t": "msg", "role": "sterling", "text": "".join(pieces), "speak": True})
        return True
    svc.send = send
    svc.ask("what's on tomorrow?")
    assert svc.voice.said[:3] == ["You've got the dentist at nine.", "Then work until five.", "Anything else?"]


def test_sentences_are_made_while_the_one_before_plays():
    import threading, time as _t
    svc, _ = make(FakeHearing())
    events = []
    class SlowSpeaker:
        volume = 1.0
        def play(self, pcm, rate): events.append("play start"); _t.sleep(0.2); events.append("play end")
    class SlowVoice:
        def say(self, text): events.append(f"make {text}"); _t.sleep(0.05); return np.zeros(10, np.float32), 24000
    svc.speaker, svc.voice = SlowSpeaker(), SlowVoice()
    svc.speak("One. Two. Three.")
    assert events.index("make Two.") < events.index("play end")      # made during the first sentence
    assert events.count("play start") == 3 and svc.mic.muted == [True, False]


def test_music_waking_vosk_shows_nothing():
    """A song wakes Vosk on a lyric: Whisper hears no "Sterling", so no listening light, no chime, no recording."""
    svc, sent = make(FakeHearing(check="I'm gonna love you if you love me"), [SPEECH] * 300)
    svc.turn([SPEECH] * 66)
    assert sent == [] and svc.mic.q.qsize() == 300 - 20  # only the short check was read


def test_wake_word_over_music_still_works():
    svc, sent = make(FakeHearing("Hey Sterling, pause the music."), [SPEECH] * 300, ["Paused."])
    svc.turn([SPEECH] * 66)
    assert {"t": "say", "text": "pause the music"} in sent and svc.voice.said == ["Paused."]
    assert [m["mode"] for m in sent if m["t"] == "mode"][0] == "listening"


def test_over_the_tv_it_doesnt_wait_for_an_answer_the_tv_would_give():
    svc, sent = make(FakeHearing("Hey Sterling, set the lights to a colour", "And now the weather."), [SPEECH] * 700, ["Which colour?"])
    svc.turn([SPEECH] * 66)
    assert [m["text"] for m in sent if m["t"] == "say"] == ["set the lights to a colour"] and sent[-1] == {"t": "mode", "mode": "idle"}


@pytest.mark.parametrize("heard,yes", [
    ("Hey Sterling.", True), ("Hey, Sterling, lights off", True), ("so I told him hey Stirling what's on", True), ("Okay Sterling", True),
    ("Sterling silver earrings", False), ("The pound sterling fell", False), ("He's still in the kitchen", False), ("He's filling it up", False),
    ("Hey, darling.", False), ("Raheem Sterling scores", False), ("a sterling effort", False), ("", False)])
def test_only_hey_sterling_wakes_it(heard, yes):
    assert said_wake(heard) is yes


def test_talking_before_hey_sterling_isnt_part_of_the_request():
    assert split_wake("and then she said hey Sterling, lights off") == (True, "lights off")


# ---------- what the wall moves with ----------
def test_loudness_follows_the_sound():
    t = np.arange(24000) / 24000
    tone = np.sin(2 * np.pi * 200 * t).astype(np.float32)
    v = loudness(np.concatenate([tone * 0.5, np.zeros(24000, np.float32), tone * 0.02]), 24000, 40)
    assert len(v) == 75 and min(v[:25]) > 90 and max(v[26:50]) == 0 and 10 < v[60] < 60
    assert loudness((tone * 16000).astype(np.int16), 24000, 40)[3] == pytest.approx(v[3], abs=2)   # either kind of sample
    assert loudness(np.zeros(10, np.float32), 24000, 40) == [0]


def test_the_wall_is_told_how_loud_each_sentence_is_unless_the_voice_is_off():
    svc, _ = make(FakeHearing())
    posted = []
    svc.post = posted.append
    svc.speak("Good evening. It's raining.")
    assert [m["t"] for m in posted] == ["level", "level"] and posted[0]["ms"] == 40 and posted[0]["v"] == [0]
    posted.clear()
    svc.speaker.volume = 0
    svc.speak("Good evening.")
    assert posted == [] and len(svc.speaker.played) == 3


def test_while_it_listens_the_wall_is_told_how_loud_he_is():
    svc, _ = make(FakeHearing("Hey Sterling, lights off."), [SPEECH] * 9 + [QUIET] * 40, ["Off."])
    posted = []
    svc.post = posted.append
    svc.turn([SPEECH] * 20)
    heard = [m["v"] for m in posted if m["t"] == "heard"]
    assert len(heard) >= 3 and all(0 <= v <= 100 for v in heard)


def test_the_wall_holds_still_while_his_words_are_worked_out():
    """That takes the whole processor: anything the wall draws meanwhile makes him wait longer (order 29)."""
    svc, sent = make(FakeHearing("Hey Sterling, lights off."), [SPEECH] * 9 + [QUIET] * 40, ["Off."])
    order = []
    svc.post = lambda m: order.append(m["t"])
    heard = svc.hearing.transcribe
    svc.hearing.transcribe = lambda pcm: (order.append("working it out"), heard(pcm))[1]
    svc.turn([SPEECH] * 20)
    assert order[order.index("hush") + 1] == "working it out" and order.count("hush") == 1
    assert "heard" not in order[order.index("hush"):]


def test_an_answer_with_no_words_ends_the_conversation():
    """"Show me the music": the screen moving is the whole answer. The wall is told it's over, or it would wait for a voice."""
    svc, sent = make(FakeHearing("Hey Sterling, show me the music."), [SPEECH] * 9 + [QUIET] * 40, [""])
    svc.turn([SPEECH] * 20)
    assert svc.voice.said == [] and [m["mode"] for m in sent if m["t"] == "mode"] == ["listening", "idle"]


# ---------- the talk button on the wall ----------
class Deaf:   # a wake word that's never heard
    def heard(self, f): return False
    def reset(self): pass


class Ends(FakeMic):
    def read(self, timeout=1.0):
        if self.q.empty():
            raise SystemExit
        return super().read(timeout)


def listen(svc, frames):
    svc.wake, svc.mic = Deaf(), Ends(frames)
    with pytest.raises(SystemExit):
        svc.listen_forever()


def test_talk_button_listens_without_the_wake_word():
    svc, sent = make(FakeHearing("Lights off."), (), ["Bedroom light off."])
    svc.on_message({"t": "listen"})
    listen(svc, [QUIET] * 5 + [SPEECH] * 20 + [QUIET] * 60)
    assert {"t": "say", "text": "Lights off."} in sent and svc.voice.said == ["Bedroom light off."]
    assert [m["mode"] for m in sent if m["t"] == "mode"] == ["listening", "speaking", "idle"]


def test_talk_button_then_silence_goes_back_to_rest():
    svc, sent = make(FakeHearing())
    svc.on_message({"t": "listen"})
    listen(svc, [QUIET] * 300)
    assert [m["mode"] for m in sent if m["t"] == "mode"] == ["listening", "idle"] and not any(m["t"] == "say" for m in sent)


def test_a_press_from_a_while_ago_is_forgotten():
    svc, sent = make(FakeHearing())
    svc.pressed = time.monotonic() - 10
    listen(svc, [SPEECH] * 20 + [QUIET] * 40)
    assert sent == []


def test_a_voice_that_doesnt_exist_falls_back_to_the_usual_one():
    from sterling_voice.engines import DEFAULT_VOICE, pick_voice
    voices = ["bf_emma", DEFAULT_VOICE]
    assert pick_voice("bf_emma", voices) == "bf_emma"
    assert pick_voice("bf_sarah", voices) == pick_voice("", voices) == DEFAULT_VOICE
