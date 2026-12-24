# Progress on the upgrade

One row per work order. States: not started, building, waiting for approval, live. This repo is public, so nothing personal goes in here.

| Order | What | State | Commit | Numbers |
|---|---|---|---|---|
| 01 | Safe to change | live | 8bba959 | exact versions: 0 of 3 before, 3 of 3 after. Home Assistant 2026.12.2 to 2026.12.3, running again in 18 s |
| 02 | Private means private | not started | | |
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
| 29 | The new look | not started | | |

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
