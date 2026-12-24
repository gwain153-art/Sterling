# Progress on the upgrade

One row per work order. States: not started, building, waiting for approval, live. This repo is public, so nothing personal goes in here.

| Order | What | State | Commit | Numbers |
|---|---|---|---|---|
| 01 | Safe to change | live | 8bba959 | exact versions: 0 of 3 before, 3 of 3 after. Home Assistant 2026.12.2 to 2026.12.3, running again in 18 s |
| 02 | Private means private | live | 8989df0 | tests 471 to 536, all passing. A spoken question is ready for Claude in 24 ms (46 before). Every prompt is about 530 tokens longer |
| 03 | Better locks, the right day, and an undo for "forget that" | not started | | |
| 04 | Never cut him off | not started | | |
| 05 | Hear the words right, and stop binning real requests | not started | | |
| 06 | Know its own name, and make the music shut up | not started | | |
| 07 | Keep talking | not started | | |
| 08 | Promises Sterling's own upgrades can't break | not started | | |
| 09 | The exam, and the new Claude models | not started | | |
| 10 | Updates with one tap | not started | | |
| 11 | Anything in Home Assistant | not started | | |
| 12 | The socket: one way to plug things in | not started | | |
| 13 | Ask from anywhere, and tell it things without talking | not started | | |
| 14 | Today: one picture that everything shares | not started | | |
| 15 | The ride to work | not started | | |
| 16 | Trains | not started | | |
| 17 | From talking about work to a OneFile entry | not started | | |
| 18 | Notes for Claude | not started | | |
| 19 | Radio and podcasts | not started | | |
| 20 | Fantasy football | not started | | |
| 21 | Parcels | not started | | |
| 22 | Lights that work without Sterling | not started | | |
| 23 | Jobs that get finished | not started | | |
| 24 | Scenes in your own words | not started | | |
| 25 | Guitar: the ten-minute test | not started | | |
| 26 | Guitar rig | not started | | |
| 27 | Prove it | not started | | |
| 28 | A proper https address (only if something needs it) | not started | | |
| 29 | The new look | in progress on branch `new-look`, not live | | Speed test on the real screen: 60 frames a second gliding, none drawn at rest. Words from speech: 1.55 s with the page closed or at rest, 2.4 s while the whole view was redrawn for talking, so now only Sterling is drawn then and nothing at all while words are worked out. The wall and phone pages are still to be rewritten. |

## Notes for the next session

### 01 Safe to change

- Home Assistant, Music Assistant and Tailscale now have exact versions in `docker-compose.yml`. Changing one of those lines restarts that program the next time `deploy/update.sh` runs, even when the version is the same.
- Both programs already had the December security fixes. Home Assistant went from 2026.12.2 to 2026.12.3; Music Assistant (2.10.16) and Tailscale (1.104.7) stayed where they were.
- Tried first on a copy of the real settings with no network: 2026.12.3 logged exactly the same errors as 2026.12.2 (all of them the missing network), so nothing new broke.
- **For order 10, which copies settings the same way:** Music Assistant keeps `library.db` and `auth.db` locked to itself while it runs, so SQLite's backup call waits for ever, and it kept no `-shm` file beside them. What works: read the `.db` and its `-wal` together, check neither changed while reading, then open the copy to fold the log in and run `integrity_check`. Or stop it first. Give every copy a time limit.
- To start a copied Music Assistant as a test it needs a network card with an address, or it exits. Don't put it on a network the live Home Assistant can see: the copy has the same identity, and Home Assistant could switch to it.
- After any Music Assistant restart, wait for `Loaded music provider Spotify` in its log before testing a song. Spotify limits how fast it can sign back in, so that took 57 s; a song tapped before then fails.
- **For order 14:** the heads-ups before calendar events (`_calendar` in `proactive.py`) read Home Assistant's copy of the calendar. The screens and answers read Google directly. If Home Assistant's own Google sign-in has lapsed, then after its next restart the heads-ups stop without a word and core logs `calendar refresh failed` every ten seconds. One source for both would fix it.
- `deploy/update.sh` wasn't used: only these three programs were restarted, one at a time, with `docker compose up -d --no-deps NAME`. Sterling's own containers weren't touched, so `/api/health` still says 09d4d2a.
- Checked live: the light off and on (0.6 s each), a song (sound card running), a calendar question (both events right, 4.0 s), Tailscale back in 2 s at the same address. Tests: 471 of 471, before and after.

### 02 Private means private

- The rule is `core/sterling/audience.py`: read the top of it before storing or showing anything new. Stored things carry two marks, `private` and `quiet`. Whatever reads them takes `include_private` and `include_quiet`, and only `screen()`, `offered()`, `asked()` and `ALOUD` say what those are for an audience. `core/tests/test_private.py` ends with a sweep: put anything new that a private chat can leave behind into it.
- Where it goes further than the order, and why:
  - An ordinary phone chat is copied to the wall, so an answer in one counts as the room. Private things are only used in private chats. His phone's own screens show everything.
  - Being asked is something Claude says, not something it's trusted with: the look-up tools have a `quiet` switch, which it turns on when money, health or something kept quiet is what he's asking about. Without it a list keeps a quiet item's place and time and shows "(kept to his phone)" for its words, so the numbering still matches.
  - Nobody files old chats, notes, journal entries or calendar titles under a topic, so those go by plain words (`quiet_topic`). It only knows the obvious ones, on purpose: "Dentist" isn't one.
  - A calendar has nowhere to keep a mark. Entries made in a private chat are remembered by title and left out of the room; ones plainly about money or health show as "Busy". Renaming one in the calendar app opens it up.
  - An answer said aloud gets the conversation without what he typed on his phone about money or health (`fit_to_say` in `brain.py`). Recall finds it when he asks.
  - The memory pass reads private lines in a call of its own, and everything filed from it is private. That's decided by which call it came from, not by the model. The extra call only happens when there are some.
  - The recall index is marked, not dropped and rebuilt, so the first start needs almost no new vectors. Rows count as private and quiet until they've been checked.
  - Outside a private chat, recall always ends by saying private chats aren't searched. It never says whether one matched.
- **For order 13:** a new device counts as the room until it's in `HIS_OWN`. `shows_in_room()` also takes every chat that isn't private to be on the wall, which is true of the phone. A device whose chats aren't copied there needs saying so in that function.
- **For orders 12, 14 and 23:** use the same two marks, and pass lists through `allowed()`.
- What was already stored is marked once, on the first start (`_mark_what_is_there` in `memory.py`). Only counts are logged.
- To undo: revert the merge and deploy. Tried on a copy: the code from before runs on a database this has changed.
- Deployed with `deploy/update.sh` in 20 s, with Sterling out for 16 s of it. The voice service reads the same `.env`, so a changed setting restarts it too. The other containers weren't touched.
- Checked live: the one-off marking did what it did on a copy; the wall lists senders without subjects; three questions typed silently on the wall gave the right answers (nothing quiet when it wasn't asked for, and the right note when it was); five minutes of logs.
- Not checked yet: the reminder test with his phone, and a spoken question. Both need him in the room.
