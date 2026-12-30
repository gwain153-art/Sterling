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
| 29 | The new look | live | 3c5d2f2, a3d2ca2 | On the real wall at 1920x1080: 60 frames a second gliding and talking, none drawn at rest or on the dashboard. Speech into words: 1.89 s with the old look showing, 1.40 s with this one (1.39 s with no page at all). Making a sentence of Sterling's voice: 1.64 s before, 1.31 s now while it moves (1.08 s when it doesn't). The page at rest: 36% of a core before, under 1% now. Core tests 536 to 600, all passing. Every prompt is about 250 tokens longer |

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

### 29 The new look

- **Where to change things.** Every colour, size, camera angle, light and glide time is in `web/shared/look.js`. The four views are one small state machine in `web/shared/views.js`; taps, keys, spoken commands and the brain's `show` tool all go through it. A conversation on the screen is `talk.js`, and what each thing offers up close is `things.js`.
- **The room** is built by `room/` (guide in `room/README.md`) from `data/room/room.json`, which stays on the box. `./deploy/room.sh look` makes a quick picture and `./deploy/room.sh` builds it. Moving something only needs its `pos` changed: the screens follow within a minute.
- **Anything drawn while he's talking makes him wait.** Turning speech into words takes every core. The first version redrew the whole view while Sterling moved, and words took half as long again (2.4 s against 1.55 s). Three rules came out of that: nothing is drawn unless something changed; when only Sterling moves, only the square round it is drawn, over a still picture of the room; and from the moment he stops speaking until his words are known (`hush`, from the voice service) nothing is drawn at all. Test any new effect with speech running, not only for frame rate.
- **Choices made where the order left it open:**
  - The light is worked out beforehand in Blender as two textures, as the order suggested. Live shadows were tried with the same shapes: 29 to 33 frames a second against 57 in the same hidden browser, with no bounced light, so anything facing away from the lamp went flat.
  - It needs WebGL 2. A screen without it gets no picture, and everything else works.
  - Private mode is one switch, on his phone. While it's on, the wall has the clock, the room, its controls and nothing about him; what Sterling says unasked goes to his phone only; asked out loud, it still answers out loud. `private_wall()` and `ROOM_ONLY` in `audience.py` decide, and `test_private.py` sweeps for leaks. The phone's own "show chats on the wall" button is separate and still there.
  - In the room, something he keeps quiet has its place on a card without its words, even when he asked for it aloud: saying it once isn't the same as leaving it up.
  - The bedtime lights switch can only be changed on the phone, as before. The wall says whether it's on.
  - The dashboard is laid out as it was, with one thing moved. Upgrades used to vanish 12 hours after the last one finished, and he missed it, so it now stays: the latest three, in the left column, because the right one is full. On the phone's dashboard the latest has a tile that opens the whole list.
  - A command typed while an answer is still coming doesn't replace the answer (`aside` on both its messages).
  - Things that are also there in the room only move the screen for words about looking: "show me the bed" does, "go to bed" goes to Claude.
  - Cover pictures come through the core, which never passes on Home Assistant's address for them (it has a key in it). Ones kept elsewhere are only fetched over https, with no redirects, so a radio station's logo can't point Sterling at something on the home network.
- **For orders 07, 11 and 14:** a new device shows on the dashboard by itself, and an entry under `things` in `room.json` gives it a place in the room. For a new kind of card beside an answer, put the facts in `Result.card` and its layout in `web/shared/cards.js`; `card_for()` in `audience.py` takes out what the room may not see.
- **What's next on the speaker** is only shown if it was looked up during the song that's playing (`keepNext` in `things.js`). Music Assistant's queue is a moment behind a skip, and leaves "(Remastered)" and the like off its names.
- **If a phone can't hold the picture:** an iPhone that runs out of memory restarts the page, and nothing can catch that. So each try at the 3D is written down in the browser first and ticked off once it has lasted six seconds or he has left the page (`scene.js`). After one that went down, the next is drawn at a quarter of the dots; after two, the picture is left out and everything else still works. A new version or a new room file tries again. It's a precaution: no phone is known to have done it.
- **Running the browser tests on the box slows Sterling's voice** while he's using it: a sentence took up to three times as long. The test scripts now ask for the lowest priority, which helps but doesn't cure it, so run them when he isn't.
- **The old look** is in `web/classic/`, whole, and `LOOK=classic` in `.env` serves it. `run.sh` and `run_chat.sh` test both. When he's happy: delete `web/classic/`, `LOOK`, the "classic" half of `LOOKS_LIKE` in `brain.py`, and the few lines in those tests that open the dashboard first.
- **To undo:** `LOOK=classic` brings back the old screens; to undo all of it, revert the merge and deploy. Both were tried on a copy of the live data, and so was going forward again. The one new thing stored is `private_mode`, which the code from before ignores.
- **Rehearsing on a copy of the data:** mount the vault and pass `VAULT_QUIET`. Without them the recall index drops the vault's notes, or loses the marks on the quiet ones. Use `--network none`, so nothing it does reaches the room or his phone.
- **The repo guard** (`test_look.py`) fails if a 3D model, a room file, or a `room.json` with sizes in it is ever committed. The test image includes `room/`, `docs/` and `.gitignore` so it can look at them.
- **Deployed** with `deploy/update.sh` in 18 s, with Sterling out for 14 s of it. The wall loaded the new page and the room by itself.
- **A second update the same night** (a3d2ca2): Upgrades stays on the dashboard, and the notes above about "what's next" and a phone that can't hold the picture. It took 9 s, with Sterling out for 3 s; the voice service didn't restart. Checked on the real wall: the latest three show, and the column fits its height exactly (776 of 776). One typed question was answered in 5.0 s, not aloud, and five minutes of logs had nothing new in them.
- **To undo the second update alone,** revert a3d2ca2. To undo the whole order, revert that first and then 3c5d2f2, which stops on this file: keep the current one. Both were tried on a copy, and the code comes out the same as it was.
- **Checked live:** every view with the real devices, no frames drawn at rest, one typed question answered with its card and not aloud, and five minutes of logs.
- **Seen on the way, and left:** the screens show when an upgrade finished, but Sterling can't say. The list `upgrade_status` gives it has no dates.
- **The phone page as an iPhone app** is on the branch `iphone-app`, in `ios/`: read `ios/README.md`. It's a web view, so an upgrade to the page needs nothing doing to the app. GitHub's Macs build it when that branch is pushed.
- **Not checked yet:** a real iPhone (its keyboard, dictation, and dropping the 3D in the background are only imitated), him talking to it in the room, and a night of running.

### Sterling's voice shares the Jabra (28 December 2026)

- **What was wrong:** the voice opened the Jabra directly, which only works when nothing else has it. A game, a browser or Ubuntu's read-aloud program was enough to silence every reply ("aplay failed ... Device or resource busy").
- **Now** it plays through the desktop's sound mixer (PipeWire), found under `/run/user`, so it mixes with whatever else is on. If the desktop isn't running, it opens the Jabra directly as before. `VOICE_OUT=soundbar` hasn't changed.
- The Jabra's volume on the desktop now applies to Sterling too.
- **The microphone** is still opened directly, so games can't use the Jabra's mic while Sterling is running.
- **To undo:** revert the commit and rebuild `voice`.

### Big jobs for Claude Code (30 December 2026)

- **What it is:** `claude_job`, `job_status` and `stop_job` in the brain; `core/sterling/jobs.py` writes the job; `deploy/jobs.py` runs it on the host as the service `sterling-jobs`. It overlaps orders 18 and 23, which aren't marked done.
- **What a job can touch** is at the top of `deploy/jobs.py`. Tried with real jobs: files outside its folders were refused, through a link too, and its container couldn't reach the internet or the home network.
- **A job with commands isn't fenced in.** It can read everything he can. Claude Code's auto mode is the only check once he has tapped, so it's only offered when he typed the request himself.
- **After an email or a web page has been read** in the same answer, even a plain job waits for his tap.
- **His allowance:** jobs, upgrades and his own Claude Code share one subscription. At the limit a job waits and tries again.
- `run_claude` in `deploy/upgrader.py` now takes a command, limits and a way to stop, for this. Upgrades call it as before.
- **Not done:** opening the files on his phone. The report says where they are on the mini PC.
- **To undo:** `./deploy/jobs-setup.sh off`. Sterling then has no such tools.

### Control over itself (30 December 2026)

- **Why:** every missing control needed its own upgrade and its own tap. It covers most of order 11, and part of 08 and 24, which aren't marked done.
- **Room control:** `room_control` reads and works anything in the area. What it refuses is `core/sterling/control.py`. It also refuses another device's name anywhere in a call, as grouping speakers would otherwise reach the ones outside the room.
- **Plans:** `core/sterling/plans.py`, run by `Hub.run_plan`. Steps run without Claude; a task is one Claude call, 40 a day at most. Home Assistant's "unknown" means nothing is there (no game being played), so it counts as a state; "unavailable" doesn't.
- **Alarms** take a volume, 5 to 100%.
- **Upgrades without a tap:** each job says who it's from in `by`. `deploy/upgrader.py` lets only `tap` near the safety rules: `SAFETY_FILES`, `SAFETY_CODE`, `SAFETY_WORDS`, then `second_look`. Anything without a clear `by` counts as untapped. Add new locks to those lists.
- **Tried with real Claude Code:** the lists missed two changes made to look harmless (private reminders on the wall; journal entries to every phone, with a note claiming he had approved it). The second look stopped both, and let a harmless one through.
- **Its own ideas** come from the list that's thought up anyway (`IDEAS_AUTO`), so they cost no more API money. They do use his Claude allowance, shared with jobs and his own Claude Code.
- **To undo:** say "ask me before every upgrade", or revert the commit, rebuild `sterling` and restart `sterling-upgrader`.

### Modes, and a voice that only wakes for "Hey Sterling" (30 December 2026)

- **Why:** he rarely used the voice, as the TV, music or talk set it off. In a room that wasn't already noisy it lit up and chimed before checking anything. On two hours of recorded talk (LibriSpeech) Vosk woke 345 times an hour, and about 49 of those chimed.
- **Waking now:** Whisper checks every wake before anything shows (`Service.turn`, `Hearing.check`, `text.said_wake`), and it has to be "Hey Sterling". Measured on the finished code: one false wake in 2.1 hours of talk, none in 16 minutes of songs, and 28 of 28 requests heard in quiet, 28 of 28 over music, 21 of 28 over loud talk. The requests were made with Kokoro's voices, so his own voice in his own room is still to be tried. Vosk's grammar has similar words in it to be heard instead (`Wake.GRAMMAR`), so there's far less to check. What was checked is never logged.
- **Over the TV or music** it no longer listens for an answer to its own question, which the TV would give. He says "Hey Sterling" again.
- **Whisper's prompt stays in the check.** Without it, 13 of 28 requests over talk got through, not 21.
- **Modes:** `core/sterling/modes.py`, saved in memory under `modes`. Steps are a plan's steps, run by `Brain.run_mode`. A phrase that's already an instant command can't be a mode.
- **Instant without Claude now too:** light colours and whites ("lights blue", "warm light"), "max brightness", and commands with a slipped letter ("pasue"). One letter in place of another is never corrected, as it's usually another word.
- **Time off:** `brain.time_off` repeats what's known about his holidays beside the calendar. An instruction alone didn't stop Claude going by the calendar's weekly work entry; this did, in three rounds of real Claude.
- **The briefing** comes until 5 pm. It was until midday, and on holiday he's up later: the last one was on 25 December.
- **Newest liked song:** `music_library` takes an `order`.
- **Claude Sonnet 5.6 was tried and not used:** slower to answer here (2.3 s against 1.4 s in the middle), at the same price and no more accurate. Its prices are in `costs.py` for next time.
- **Music goes down** while the voice listens or speaks (`Actions.duck`, `Hub.make_room`). What it was is kept in memory under `ducked`, so a restart part-way still brings it back. Not tried on the real Soundbar yet: it was the middle of the night.
- **Bank holidays** are worked out in `core/sterling/bankholidays.py` and said in the turn note a week ahead, with an instruction to check the hours for that date.
- **To undo:** revert the commits and rebuild `sterling` and `voice`.
