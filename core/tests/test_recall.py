"""Contextual memory: only what bears on the message reaches Claude, from facts, old chats and the vault."""
import re
import zlib

import numpy as np
import pytest

from sterling.actions import Actions
from sterling.brain import Brain
from sterling.home import FakeHome
from sterling.memory import Memory
from sterling.recall import Recall, note_chunks, vault_chunks
from helpers import FakeClaude, resp, settings, text, tool

STOP = {"the", "a", "is", "to", "and", "of", "it", "for", "on", "in", "my", "his", "he", "i", "what", "s", "does", "do", "with"}


class WordEmbedder:
    """Stands in for the model: a bag of words hashed into 512 slots, so shared words mean a high score."""
    calls = 0

    def _vec(self, t):
        v = np.zeros(512, np.float32)
        for w in re.findall(r"[a-z0-9]+", t.lower()):
            if w not in STOP:
                v[zlib.crc32(w.encode()) % 512] += 1
        n = np.linalg.norm(v)
        return v / n if n else v

    def embed(self, texts):
        WordEmbedder.calls += len(texts)
        return np.stack([self._vec(t) for t in texts])

    def embed_query(self, t):
        return self._vec(t)


NOTE = """---
title: Motorbike
type: area
status: active
updated: 2026-11-17
description: Transport for the apprenticeship commute
---

Rides the Honda motorbike to Shaftesbury for 7:30 starts.

## Salisbury parking
Motorcycles park free in marked bays at Salt Lane car park.
"""


def vault(tmp_path):
    (tmp_path / "20-areas").mkdir()
    (tmp_path / "20-areas" / "motorbike.md").write_text(NOTE)
    (tmp_path / "90-archive").mkdir()
    (tmp_path / "90-archive" / "jarvis.md").write_text("---\ntitle: Jarvis\nstatus: dead\n---\nOld assistant idea.\n")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "x.md").write_text("not a note")
    (tmp_path / "CLAUDE.md").write_text("instructions for Claude, not notes")
    return tmp_path


def test_notes_are_cut_at_headings_with_their_status(tmp_path):
    chunks = note_chunks(vault(tmp_path) / "20-areas" / "motorbike.md", tmp_path)
    assert [c[0] for c in chunks] == ["20-areas/motorbike.md#0", "20-areas/motorbike.md#1"]
    assert chunks[0][1] == "Motorbike (active, updated 2026-11-17)"
    assert "Transport for the apprenticeship commute" in chunks[0][2] and "Shaftesbury" in chunks[0][2]
    assert chunks[1][2].startswith("Motorbike > Salisbury parking")
    refs = [c[0] for c in vault_chunks(tmp_path)]
    assert any(r.startswith("90-archive/jarvis.md") for r in refs)
    assert not any(".git" in r or "CLAUDE" in r for r in refs)
    assert "archived" in [c for c in vault_chunks(tmp_path) if c[0].startswith("90-archive")][0][1]


def test_long_sections_are_split():
    from sterling import recall
    import tempfile, pathlib
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "n.md").write_text("# Big\n" + "\n".join(f"- line {i} " + "word " * 20 for i in range(40)))
    chunks = note_chunks(d / "n.md", d)
    assert len(chunks) > 3 and all(len(c[2]) < recall.CHUNK_CHARS + 200 for c in chunks)


def test_index_follows_changes_and_reuses_vectors(tmp_path):
    mem = Memory(":memory:")
    fid = mem.add_fact("Rides a motorbike to work in Shaftesbury.", "routine")
    mem.add_fact("George is 17.", "about")                       # core: always in the prompt, never indexed
    r = Recall(mem, WordEmbedder(), vault(tmp_path))
    assert r.sync() > 0 and r.ready
    keys = set(r._keys)
    assert f"fact:{fid}" in keys and not any(k.startswith("fact:2") for k in keys)
    WordEmbedder.calls = 0
    assert r.sync() == 0 and WordEmbedder.calls == 0              # nothing changed, nothing embedded
    mem.update_item("facts", fid, "Drives to work now.")
    (tmp_path / "90-archive" / "jarvis.md").unlink()
    assert r.sync() == 1
    assert not any(k.startswith("vault:90-archive") for k in r._keys)
    assert [h.text for h in r.search("drives to work", min_score=0.3) if h.kind == "fact"] == ["Drives to work now."]


def test_search_finds_relevant_and_skips_chat_already_in_view(tmp_path):
    mem = Memory(":memory:")
    mem.log("phone", "user", "my dentist appointment is on tuesday at nine")
    mem.log("phone", "sterling", "Noted, Tuesday at nine.")
    late = mem.log("phone", "user", "the dentist moved it to wednesday")
    r = Recall(mem, WordEmbedder(), vault(tmp_path))
    r.sync()
    hits = r.search("when is the dentist", min_score=0.1)
    assert {h.kind for h in hits} == {"chat"} and len(hits) == 2
    assert "You: Noted, Tuesday at nine." in hits[-1].text or "You: Noted, Tuesday at nine." in hits[0].text
    ids = sorted(int(h.ref) for h in hits)
    assert len(r.search("when is the dentist", min_score=0.1, skip_chat_after=ids[-1])) == 1
    # another chat (the Chats tab) leaves out its own messages, whatever their ids
    assert [h.ref for h in r.search("when is the dentist", min_score=0.1, skip_refs={str(ids[0])})] == [str(ids[-1])]
    assert r.search("parking in salisbury", min_score=0.2)[0].ref == "20-areas/motorbike.md#1"
    assert r.search("quantum chromodynamics", min_score=0.2) == []


def brain_with_recall(tmp_path, script):
    s = settings(anthropic_key="x")
    mem = Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude(script))
    b.recall = Recall(mem, WordEmbedder(), vault(tmp_path))
    return b, mem


@pytest.mark.asyncio
async def test_only_core_facts_in_the_prompt_and_matches_in_the_turn(tmp_path, monkeypatch):
    import sterling.brain as brain
    monkeypatch.setattr(brain, "MIN_SCORE", 0.2)
    b, mem = brain_with_recall(tmp_path, [resp("end_turn", text("Bays at Salt Lane are free."))])
    mem.add_fact("Lives in Gillingham, Dorset.", "about")
    mem.add_fact("Plays Fantasy Premier League with friends.", "other")
    b.recall.sync()
    mem.log("phone", "user", "where can I park the motorbike in Salisbury")
    await b.respond("where can I park the motorbike in Salisbury")
    call = b.client.calls[0]
    memory = call["system"][2]["text"]
    assert "Gillingham" in memory and "Fantasy" not in memory
    note = call["messages"][-1]["content"]
    assert "Memory matched to his message" in note and "Salt Lane" in note and "Motorbike (active, updated 2026-11-17)" in note
    assert "Fantasy" not in note


@pytest.mark.asyncio
async def test_a_fact_saved_last_turn_is_matched_the_next(tmp_path, monkeypatch):
    import sterling.brain as brain
    monkeypatch.setattr(brain, "MIN_SCORE", 0.2)
    b, mem = brain_with_recall(tmp_path, [
        resp("tool_use", tool("remember", {"kind": "fact", "text": "Captains Haaland in fantasy football.", "topic": "other"})),
        resp("end_turn", text("Noted.")),
        resp("end_turn", text("Haaland, as ever.")),
    ])
    b.recall.sync()
    mem.log("phone", "user", "I always captain Haaland")
    await b.respond("I always captain Haaland")
    mem.log("phone", "user", "who should I captain in fantasy football")
    await b.respond("who should I captain in fantasy football")
    assert "Captains Haaland" in b.client.calls[2]["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_recall_tool_searches_notes_and_words(tmp_path, monkeypatch):
    import sterling.brain as brain
    monkeypatch.setattr(brain, "RECALL_TOOL_MIN", 0.2)
    b, mem = brain_with_recall(tmp_path, [
        resp("tool_use", tool("recall", {"query": "motorbike parking Salisbury MOT"})),
        resp("end_turn", text("Salt Lane.")),
    ])
    mem.log("phone", "user", "the bike needs an MOT in March")
    b.recall.sync()
    mem.log("phone", "user", "where do I park?")
    await b.respond("where do I park?")
    out = b.client.calls[1]["messages"][-1]["content"][0]["content"]
    assert "Salt Lane" in out and "MOT in March" in out   # his note, and his message found by its words


@pytest.mark.asyncio
async def test_without_the_index_every_fact_is_in_the_prompt():
    s = settings(anthropic_key="x")
    mem = Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([resp("end_turn", text("Hi."))]))
    mem.add_fact("Plays Fantasy Premier League with friends.", "other")
    mem.log("phone", "user", "hi")
    await b.respond("hi")
    assert "Fantasy" in b.client.calls[0]["system"][2]["text"]


def test_link_lists_device_commands_and_one_liners_are_left_out(tmp_path):
    (tmp_path / "n.md").write_text("---\ntitle: N\n---\nReal content here.\n\n## Related\n- [[a]]\n- [[b]]\n\n## More\n[[a]] · [[b]]\n")
    assert [c[2] for c in note_chunks(tmp_path / "n.md", tmp_path)] == ["N\nReal content here."]
    mem = Memory(":memory:")
    mem.log("phone", "user", "turn the bedroom light off please now")
    mem.log("phone", "sterling", "Bedroom light off.", kind="fast")
    mem.log("phone", "user", "make the bedroom light purple at eighty")
    mem.log("phone", "sterling", "It's purple.", actions=[{"r": "Bedroom light purple.", "ok": True}])
    mem.log("phone", "user", "is that 20")
    mem.log("phone", "user", "my sister Anna is visiting next weekend")
    mem.log("phone", "user", "my sister Anna is visiting next weekend")
    r = Recall(mem, WordEmbedder(), None)
    r.sync()
    assert [row[3] for row in r._rows] == ["George: my sister Anna is visiting next weekend"]


def test_band_drops_weak_matches_after_a_strong_one(tmp_path):
    mem = Memory(":memory:")
    mem.add_fact("Parks the motorbike at Salt Lane in Salisbury.", "routine")
    mem.add_fact("Salisbury is where his college is.", "work")
    r = Recall(mem, WordEmbedder(), None)
    r.sync()
    q = "where to park the motorbike at salt lane in salisbury"
    assert len(r.search(q, min_score=0.1)) == 2
    assert len(r.search(q, min_score=0.1, band=0.2)) == 1
