"""Who will see or hear something, decided in one place. Imports nothing from the rest of Sterling.

There are two audiences:
- the room: the wall and the voice service. Assume someone else is there. An ordinary phone chat is copied to the wall,
  so an answer in one is for the room as well.
- George: his own devices, which today means his phone. A private chat there goes nowhere else.

Everything stored has one of three marks:
- private: it came from a private chat. The room never gets it.
- quiet: about money or health, or a note he has listed (VAULT_QUIET). The room isn't offered it, and gets it only if he
  asks for it there. In a list it keeps its place without its words (KEPT).
- neither: it can go anywhere.

What an audience may not have is never sent to it: not to its screens, and not to Claude for an answer given there.
Nothing relies on asking Claude to be discreet.

Whatever reads stored things takes include_private and include_quiet. screen(), offered(), asked() and ALOUD are the
only places that say what those are.

Private mode is the switch on his phone, for when someone else is there. While it's on the wall shows a clock, the room and
its controls, and nothing about him at all (see Hub.snapshot, ROOM_ONLY and private_wall), and what Sterling would have said
there without being asked goes to his phone. Asked out loud, it still answers out loud."""
from __future__ import annotations

import re

HIS_OWN = ("phone",)                  # a new device counts as the room until it's listed here
QUIET_TOPICS = ("health", "money")
KEPT = "(kept to his phone)"
ROOM_ONLY = {"chat", "journal", "approve"}   # what the wall can't be used for while private mode is on
WORDS = {"delta", "step", "split", "busy", "convo", "reminder", "proactive", "upgrade", "journal_saved"}   # messages that are his words, or Sterling's to him
ALOUD = {"include_private": False, "include_quiet": False}   # for the room without anyone asking: a briefing, every prompt


def in_room(kind: str | None) -> bool:
    """Will the room see or hear this? Anything that isn't one of George's own devices counts as the room."""
    return kind not in HIS_OWN


def shows_in_room(kind: str | None, private: bool) -> bool:
    """The same for an answer: one in an ordinary phone chat is copied to the wall."""
    return in_room(kind) or not private


def screen(kind: str | None) -> dict:
    """What a screen or the voice service may be sent."""
    his = not in_room(kind)
    return {"include_private": his, "include_quiet": his}


def offered(kind: str | None, private: bool) -> dict:
    """What Claude may be given for an answer in this chat that nobody has asked for."""
    his = not shows_in_room(kind, private)
    return {"include_private": his, "include_quiet": his}


def asked(kind: str | None, private: bool) -> dict:
    """What it may look up once he has asked: the quiet things too, wherever he is."""
    return {**offered(kind, private), "include_quiet": True}


def allowed(items: list[dict], include_private: bool = True, include_quiet: bool = True) -> list[dict]:
    """The ones this reader may have, by their marks."""
    return [x for x in items if (include_private or not x.get("private")) and (include_quiet or not x.get("quiet"))]


def card_for(kind: str | None, card: dict) -> dict:
    """What a screen may show beside an answer. In the room, something quiet keeps its place without its words even when
    he asked for it there: saying it once isn't the same as leaving it up."""
    items = [x if screen(kind)["include_quiet"] or not x.get("quiet") else {**x, "title": KEPT, "where": ""}
             for x in allowed(card.get("items", []), include_private=screen(kind)["include_private"])]
    items = [{k: v for k, v in x.items() if k not in ("quiet", "private")} for x in items]
    return {**card, "items": items} if "items" in card else card


def private_wall(msg: dict) -> dict | None:
    """A message as the wall may have it in private mode: Sterling can answer aloud, but nothing said stays up to be read.
    None: not at all. Words the wall itself has to speak (there's no voice service) still go, marked not to be shown."""
    if msg["t"] in WORDS and not msg.get("ring"):   # an alarm going off: everyone can hear it, and its buttons are on the wall
        return None
    if msg["t"] == "msg" and "chat" in msg:   # one without a chat only says why a button didn't work
        return {**msg, "text": msg["text"] if msg.get("speak") else "", "unseen": True}
    return msg


def quiet_note(path: str, words) -> bool:
    """Is this vault note on his quiet list? Any listed word anywhere in its path, in upper or lower case."""
    path = path.lower()
    return any(w.strip().lower() in path for w in words if w.strip())


_PLAINLY = {
    "health": r"medications?|medicines?|meds|antidepressants?|painkillers?|inhalers?|insulin|prescriptions?|prescribed"
              r"|diagnos(?:is|ed)|symptoms?|depress(?:ed|ion)|anxiety|panic attacks?|therap(?:y|ists?)|counsell(?:ing|ors?)"
              r"|physio(?:therapy|therapist)?|asthma|diabet(?:es|ic)|allerg(?:y|ies|ic)|blood (?:tests?|pressure)|vaccinations?"
              r"|(?:mental|sexual) health|(?:doctor|hospital|clinic|gp)(?:'?s)? appointments?|surgery|(?:my|his) (?-i:GP)|^\s*(?-i:GP)\s*$",
    "money": r"savings|saving (?:up|for|money)|salary|wages?|payslips?|payday|(?-i:ISAs?)|(?:lifetime|cash|shares) isas?|debts?"
             r"|(?:student|bank|personal|car) loans?|overdraft|mortgage|pension|invest(?:s|ed|ing|ments?|ors?)?|budgets?|budgeting"
             r"|income|net worth|bank (?:account|balance|statement)s?|credit (?:cards?|score)",
}
_PLAINLY = {topic: re.compile(rf"(?<!\w)(?:{words})(?!\w)" + (r"|[£$€]\s?\d" if topic == "money" else ""), re.I | re.M)
            for topic, words in _PLAINLY.items()}


def quiet_topic(text: str) -> str:
    """"health" or "money" if the words are plainly about one of those, otherwise "". It's for what nobody has sorted: old
    chats, notes, calendar titles, a fact filed under something else. A miss is what a private chat is for, and a false
    alarm only means it isn't brought up in the room until he asks."""
    return next((topic for topic, words in _PLAINLY.items() if words.search(text or "")), "")
