"""Pure text helpers for the voice service: finding "Hey Sterling" in a transcript and tidying replies for speech."""
from __future__ import annotations

import difflib
import re

# How speech-to-text tends to spell the wake word.
WAKE_WORDS = {"sterling", "stirling", "starling", "sterlin", "stirlin", "sterlings", "sterlin'"}
GREETINGS = {"hey", "hi", "hay", "a", "ok", "okay", "oi", "right"}
CALLS = {"hey", "hi", "hay", "hei", "ok", "okay", "oi", "hello"}   # what has to come straight before the name to wake it
# Whisper "hears" these in silence or noise. Never send them to Sterling on their own.
HALLUCINATIONS = {"", "you", "thank you", "thanks", "thank you very much", "thanks for watching",
                  "thank you for watching", "bye", "okay", "ok", "hmm", "uh", "um", "so"}

_word = re.compile(r"[^\W_]+(?:'[^\W_]+)?")


def _norm(token: str) -> str:
    return re.sub(r"[^a-z']", "", token.lower())


def split_wake(transcript: str) -> tuple[bool, str]:
    """Find the wake word at the start of a sentence. Returns (found, the request after it).
    "Hey Sterling, lights off." -> (True, "lights off"); "Sterling?" -> (True, "").
    Only greetings ("hey", "okay") may come before it in its sentence, so "the starling is darling" doesn't
    count, but "...so yeah. Hey Sterling, lights off" does (the audio holds a moment before the wake word)."""
    tokens = transcript.split()
    lead = True  # every word so far in this sentence is a greeting
    for i, tok in enumerate(tokens):
        word = _norm(tok)
        called = i > 0 and _norm(tokens[i - 1]) in CALLS   # "hey Sterling" counts even mid-sentence: someone was talking over it
        if (lead or called) and word in WAKE_WORDS:
            rest = " ".join(tokens[i + 1:])
            return True, rest.lstrip(" ,.!?;:-–—").rstrip(" ,.;:-–—")
        lead = (lead and word in GREETINGS) or tok[-1:] in ".!?"
    if any(_norm(tok) in WAKE_WORDS for tok in tokens):  # "Sterling" was heard clearly, just not as a wake word
        return False, transcript.strip()
    return _fuzzy_wake(tokens, transcript)


def said_wake(transcript: str) -> bool:
    """Was "Hey Sterling" really said? A greeting straight before the name, anywhere in it: the check that comes before
    Sterling shows or plays anything. "Sterling" by itself isn't enough, as people on the TV say it too."""
    words = [_norm(t) for t in transcript.split()]
    return any(a in CALLS and b in WAKE_WORDS for a, b in zip(words, words[1:]))


def _letters(s: str) -> str:
    return re.sub(r"[^a-z]", "", s.lower())


def _fuzzy_wake(tokens: list[str], transcript: str, at_least: float = 0.65) -> tuple[bool, str]:
    """Whisper sometimes writes "Hey Sterling" as "He's filling" or "He's still in". The wake word detector
    already heard "Sterling", so a close match in the first one to three words counts."""
    best, cut = 0.0, 0
    for n in range(1, min(3, len(tokens)) + 1):
        r = difflib.SequenceMatcher(None, _letters(" ".join(tokens[:n])), "heysterling").ratio()
        if r > best:
            best, cut = r, n
    if best >= at_least:
        return True, " ".join(tokens[cut:]).lstrip(" ,.!?;:-–—").rstrip(" ,.;:-–—")
    return False, transcript.strip()


def worth_sending(text: str) -> bool:
    """False for empty or noise-only transcripts ("Thank you.", "you")."""
    return _norm_phrase(text) not in HALLUCINATIONS


def _norm_phrase(text: str) -> str:
    return " ".join(_word.findall(text.lower()))


def for_speech(text: str) -> str:
    """Strip anything that reads badly aloud: markdown, links, bullet marks, degree signs."""
    t = re.sub(r"https?://\S+", "a link", text)
    t = re.sub(r"[*_`#>|]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = t.replace("°C", " degrees").replace("°", " degrees")
    t = re.sub(r"(\d)%", r"\1 percent", t)
    return re.sub(r"\s+", " ", t).strip()


def sentences(text: str) -> list[str]:
    """Split a reply into sentences so the first one can be spoken while the rest are made."""
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])", text.strip())
    return [p for p in (s.strip() for s in parts) if p]
