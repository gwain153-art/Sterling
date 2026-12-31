# Sterling

George's room assistant. One brain on the Q558 mini PC, two screens:

- **Wall** (`/wall`): the monitor on the wall. Your own room in 3D, lit the colour your lamp really is, with the clock and at most two lines that matter now. Talk to it and Sterling comes forward, with what you asked about beside it. Tap something in the room, or say "show me the music", to go up close and get its controls. One tap, or "show me the dashboard", shows everything at once. Phone chats show here silently, except private ones. Red means something needs you.
- **Phone** (`/phone`): the same four views, upright. It opens on the room with a talk button under your thumb. The dashboard has the work journal, memory and the Inbox (approvals, reminders and the wall's night mode) along the top. Private mode keeps a chat on the phone, along with everything that comes of it.

**The 3D room** is built from a description kept in `data/room/`, never in this repo: [room/README.md](room/README.md) says how. With no room there, Sterling sits on a plain background and everything else works. Colours, light, camera and sizes are all in `web/shared/look.js`. `LOOK=classic` in `.env` brings the old screens back.

```
phone ─┐                      ┌─ Home Assistant ── bulb, heating, Spotify, calendar, phone notifications
       ├─ Sterling core :8000 ┤
wall ──┘   (this repo)        └─ Claude API ── everything that isn't an instant device command
```

**Fast lane:** short device commands ("lights off", "lights to 30%", "pause", "volume up", "heating to 21") run instantly with no AI and no cost, but only when that device is connected. Everything else, questions, "night", reminders, "what's on", goes to Claude (Sonnet, reasoning on), which streams its answer to the phone and wall.

**Memory:** tell Sterling something about yourself and it keeps it; say "from now on…", "always…", "never…" or "stop doing…" and it saves a rule that overrides its defaults. Both live in `data/sterling.db` (tables `facts` and `rules`), so they survive rebuilds. See, edit or delete every one on the phone (brain icon, top right). When things go quiet, a background pass files anything it missed and folds old chat into a running summary. It never invents facts about you and never stores passwords, card numbers or codes. Ask "What do you know about me?" for a straight answer.

**Who sees and hears what:** other people come into the room, so the wall and the voice service only get what's fit for company. A private chat stays on the phone, and so do the reminders, approvals, upgrades and calendar entries made in it, and whatever Sterling learned there. Anything about money or health, and any note with a word from `VAULT_QUIET` in its path, isn't brought up in the room, but ask for it there and you'll get it. The wall shows who an email is from, not what it's about. An ordinary phone chat shows on the wall, so its answers follow the room's rules too.

**Speaking first:** the first time you show up after night mode (open the phone app, touch the wall, or talk to it) before 5 pm, Sterling gives a short spoken briefing: calendar, weather, reminders, overnight upgrades and anything from memory that matters today. Then heads-ups (an event in 15 minutes, time to leave for work) and a welcome when you get home, if Home Assistant knows where your phone is. Nothing at night, at most `PROACTIVE_PER_HOUR` an hour, and "less of that" or "don't tell me about X" becomes a rule. It only ever talks: device changes still need you to ask. `PROACTIVE=off` silences it.

**Lights off at bedtime:** at night (until 4 am), when your iPhone's Sleep Focus comes on, the lights dim, then go off five minutes later. Once a night, not while music plays, and changing the light cancels it. Switch it off in the phone's Inbox. It needs the Focus, Focus name and Battery sensors on in the Home Assistant app; heads-ups also mention a low phone battery.

**Lights off when you're out:** the other thing Sterling does unasked. When your phone (the Home Assistant app) has said you're away for 10 minutes, lights left on dim, then go off a minute later, and the light's tile says so. They never come back on by themselves, and it leaves them alone if a light was changed after you left. The wall screen goes nearly black at the same 10 minutes and comes back to normal when you're home (touching it brightens it for a minute). Switch it all on or off at the bottom of the phone's Inbox, or just ask.

**Safety rules built in:** phones need the PIN; heating above `HEATING_MAX` waits for your tap; Claude stops at `MONTHLY_TOKEN_CAP` tokens a month (cache reads count a twentieth, as they cost a twentieth).

**Voice:** say "Hey Sterling" to the Jabra speakerphone, then the request, in one breath or after the chime. It shows on the wall and Sterling answers out loud. All offline on the box (see [Voice](#voice)).

**Sophie's here:** saying or typing "Sophie's here" turns the bedroom light red at 40% and plays "Earned It" by The Weeknd on the Soundbar, then similar songs.

**Work journal:** say "start my work journal" (or press Start in the Work journal section: Journal on the wall, the notebook icon on the phone's dashboard) and just talk: the Jabra writes down everything, no wake word, until you say "end journal". On the phone, type or dictate with the keyboard's mic. Claude then tidies it into notes in your own plain words with a short title, saved with the date and time and the original transcript (`journal` table in `data/sterling.db`). Past entries are listed newest first, searchable by words and date, and Sterling can be asked about them. Ask it to correct a word in an entry, add a line to one, or undo the last change: the transcript never changes, and the earlier wording is kept (`journal_edits` table).

**Deep Think:** the switch on the wall (tap the monitor in the room, or use the dashboard) moves Sterling's answers to Claude Opus (`STERLING_DEEP_MODEL`, about twice the cost) and fades the whole screen to black, grey and white. It stays on, even through a restart, until you press it again. Upgrade ideas are always thought up by that model, whether the switch is on or not, without changing the screen.

**Browser:** Sterling can use websites in its own Chrome window on the mini PC ("open OneFile and log two hours of shadowing"). You sign in there yourself; it can't read or type passwords, codes or card numbers. Anything that could submit, send, buy, save or delete waits for your tap in approvals, showing the page and what's in the form, and is refused if the page has changed since.

**Apps on the mini PC:** "open Roblox", "open Chrome". It opens anything in the mini PC's app menu, and nothing else: it can't close, install or delete apps, or run commands. If it isn't sure which one you mean, it asks. "Call Chess with Claude the board game" adds a name of your own. Needs the host helper too.

**Its own systems:** ask Sterling how it's doing, to restart something that's stuck, or to change a setting. Needs the host helper (`./deploy/host-helper-setup.sh`), which only does a short fixed list of things. `HEATING_MAX` and `MONTHLY_TOKEN_CAP` wait for your approval, settings can't be changed by voice, and Sterling can't approve anything itself.

**If Home Assistant stops answering:** the next thing you ask for makes Sterling reconnect to it, restart it if it's still silent after about 20 seconds (at most once in ten minutes, through the host helper), and try again once it's back. It says which of those happened. If nothing works, it notes the request as unfinished and doesn't send it later by itself; a newer command for the same device replaces it. The device tiles say "Home Assistant reconnecting" meanwhile.

**Big jobs:** ask for something that takes real work ("research e-bikes under £1000 and make me a spreadsheet") and Sterling hands it to Claude Code on the mini PC, on your Claude subscription. It works in the background, Sterling tells you when it's done, and the report is in the phone's Inbox. Files go in `~/Sterling Jobs`. With only the web and its own folder a job starts straight away; one that needs your folders, or to run commands on the PC, waits for your tap and says exactly what it'll have. Commands can only be asked for by typing. Set it up once with `./deploy/jobs-setup.sh` (after the upgrader), and `./deploy/jobs-setup.sh off` turns it off.

**Self-upgrades work:** ask Sterling for a change from your phone, approve it in the inbox, and Claude Code builds, tests and deploys it.

---

## Set it up on the Q558 (tonight)

### 1. Install Ubuntu
1. Boot the Q558 into its Windows once, download **Ubuntu 24.04 LTS Desktop** and **Rufus**, and flash the USB stick.
2. Restart, press **F12** for the boot menu, pick the USB stick, and choose **Install Ubuntu**.
3. Pick "Erase disk". Username `george`, and tick **Log in automatically**.

### 2. Get it online
Ethernet if you can. Otherwise plug your iPhone in by USB and turn on **Personal Hotspot** (Ubuntu uses it straight away), or use a Linux-friendly Wi-Fi dongle.

### 3. Get the code
Open **Terminal** (Ctrl+Alt+T) and run:
```bash
sudo apt update && sudo apt install -y git gh curl
gh auth login                       # GitHub.com > HTTPS > log in with a web browser
gh repo clone gwain153-art/sterling
cd sterling
```

### 4. Install
```bash
./deploy/install.sh
```
This installs Docker, makes your settings file with a phone PIN, starts Home Assistant and Sterling, and sets the wall screen to open full screen on login. At the end it prints the phone address and PIN. Log out and in again (or run `./deploy/wall.sh &`) to see the wall.

It starts in **demo mode** (a pretend room), so you can check everything works before connecting anything real.

### 5. Phone
On the same Wi-Fi, open Safari at the address it printed (like `http://192.168.1.50:8000/phone`) and enter the PIN. Then **Share > Add to Home Screen** and it opens like an app.

### 6. Connect the real room (Home Assistant)
1. Open `http://<ip>:8123` and make your Home Assistant account.
2. **Settings > Devices & services > Add integration**:
   - **TP-Link Smart Home** for the Tapo bulb (set the bulb up in the Tapo app first)
   - **Spotify:** see [Spotify](#spotify) below. The HomePod is AirPlay only, so Spotify goes through Music Assistant.
   - **Hive** or **Google Nest** for the heating
   - optional **Google Calendar**
3. Optional notifications: install the **Home Assistant** app on your iPhone and log in. Your phone shows up as `notify.mobile_app_<name>`.
4. Make a token: click your name (bottom left) > **Security** > **Long-lived access tokens** > Create. Copy it.
5. Edit the settings: `nano .env`
   - `HA_TOKEN=` paste the token
   - `STERLING_AREA=bedroom`: the Home Assistant **area** Sterling looks after (its ID, shown in **Settings > Areas** in the address bar).
     Sterling finds every light, climate and media player in that area by itself and uses Home Assistant's own names for them.
     It checks again on every refresh, so a device you add to the area appears within a minute, and one that goes unavailable disappears. No restart needed.
     To add the bulb or the heating later, open the device in Home Assistant and set its **Area** to Bedroom. That's all.
   - Only if `STERLING_AREA` is empty: `LIGHT_ENTITY`, `HEATING_ENTITY`, `MEDIA_ENTITY` (IDs from **Settings > Entities**) are used instead.
   - `CALENDAR_ENTITY` (optional): otherwise a `calendar.*` entity in the area is used.
   - `NOTIFY_SERVICE=mobile_app_<name>` (without `notify.`)
6. Save (Ctrl+O, Enter, Ctrl+X) and run `./deploy/update.sh`.

The "Demo mode" badge disappears and the tiles show your real room. Anything not connected is simply not shown, on the phone, the wall, and in what Sterling says.

### 7. Claude
1. At console.anthropic.com, make an API key in your Sterling workspace, and set a **monthly spend limit** there.
2. Put it in `.env` as `ANTHROPIC_API_KEY=` and run `./deploy/update.sh`.

### 8. Drive it from your phone (Claude Code Remote Control)
Do this once at the box, then you never need its keyboard again.
```bash
curl -fsSL https://claude.ai/install.sh | bash   # install Claude Code
sudo apt install -y tmux
cd ~/sterling
claude                                            # first run: /login with your Claude (Pro) account, then /exit
tmux new -s claude                                # a session that survives closing the terminal
claude remote-control                             # prints a session link
```
Open the **Claude** app on your iPhone. The session shows up under Code (or open the link it printed). Everything runs on the Q558. Your phone is just the screen.
To start it on every boot (in tmux session `claude`, restarted if it exits), run once: `./deploy/remote-control-setup.sh`. See it with `tmux attach -t claude` (detach: Ctrl+B then D). Status: `systemctl --user status sterling-remote-control`.

### 9. Self-upgrades (Claude Code on your Pro plan)
Sterling can change its own code. What you type that it can't do yet, it builds: straight away, with no tap. It also builds one idea of its own a day, when nobody has talked to it for 45 minutes. Say "only build what I ask for" or "ask me before every upgrade" to change that. Upgrades can only be started from your own typed chat, never by voice, and never by emails, web pages or calendar text.

**What still needs your tap** (it arrives in your phone inbox with the full details): anything near a safety rule, meaning approvals, the heating limit, email, the browser, settings, private things, or what the code can reach outside the house. Also anything from a private chat, about money or health, or asked for just after Sterling read an email or a web page, and anything past 8 in a day. The upgrader checks this itself, in code an upgrade can't touch, and then a second Claude Code reads the change and looks for ways round it. If either finds something, nothing goes live and it comes to your inbox instead.

Once, at the box (needs `claude` logged in with your Pro account, step 8):
```bash
cd ~/sterling && ./deploy/upgrader-setup.sh
```
This installs a user service, `sterling-upgrader`, that takes jobs from `data/upgrades/` one at a time. For each job it:
1. checks `~/sterling` is clean and on `main` (otherwise the job is **blocked**),
2. makes a separate worktree on branch `upgrade/<id>`,
3. runs Claude Code headless **on your subscription** (it removes `ANTHROPIC_API_KEY` and refuses to run unless `claude auth status` says claude.ai). Claude can only read and edit files and run the tests (inside Docker, with no network). No shell, git, installs or network. 60 turns, 30 minutes max,
4. rejects any change to `.env`, `data/`, `deploy/` (the upgrader guards itself), `docker-compose.yml` or `homeassistant/`,
5. runs the full test suite. If tests fail, the test count drops, or nothing changed, the job is **failed** and live is untouched,
6. without your tap: compares the change with the safety rules, then has a second Claude Code look it over,
7. fast-forwards `main`, rebuilds, and waits for `/api/health` to report the new version. Healthy: pushes and marks it **done**. Not healthy: resets to the old commit, rebuilds, and marks it **rolled_back**.

If you hit the Pro usage limit, the job waits (**waiting**) and retries later. Sterling tells you when a job is done, failed or rolled back (on the wall only outside night hours), and the inbox lists every upgrade with its status and a plain-English summary. Ask "how's my upgrade going?" anytime. One you reject is kept in the list too (**rejected**, never built), and you can ask Sterling to send it to your inbox again. Ask Sterling to delete or reword one that's still waiting for your approval and it's withdrawn from the inbox, or replaced there by the new version. If you ask for one much like another that's still open, Sterling tells you before proposing it.

### Modes
Your own names for how you like the room: "make a cleaning mode: light full and white". After that, saying or typing "cleaning mode" sets it at once, with no Claude call, and it's a button in the phone inbox. Change one by saying how it should be now, or ask what modes you have. A mode's steps are the same as a plan's, so it can't do more than a spoken request.

### Plans and room control
Ask for anything later, in any mix: "at 9 play this at 60% and put the light on", "whenever I start a game, dim the light", "every weekday at 7 tell me if I need a coat". Your plans are listed in the phone inbox with a Cancel button. A plan can do what a spoken request can and no more. Sterling can also work everything Home Assistant has in your room, not only what has a tile. It can't touch other people's devices, locks or doors.

| Upgrader task | Command |
|---|---|
| Is it running? | `systemctl --user status sterling-upgrader` |
| Live log | `journalctl --user -u sterling-upgrader -f` |
| Job list | `python3 deploy/upgrader.py status` |
| One job's details | `cat data/upgrades/<id>.json` and `data/upgrades/<id>.log` |

---

## Voice

Plug the Jabra Speak into the Q558. `docker compose up -d --build` starts the `voice` container next to Sterling. It finds the speakerphone by name, so there's nothing to set.

- **Wake word:** "Hey Sterling" ("Sterling" by itself doesn't count, as people on the TV say it). Vosk listens for it all the time with a tiny grammar, then Whisper (`small.en`) checks it before anything lights up or chimes, so TV, music and talk pass by unnoticed. What was checked and wasn't for Sterling is thrown away, and never written down.
- **Talking:** "Hey Sterling, lights off" in one go, or "Hey Sterling", wait for the chime, then ask. If Sterling answers with a question, just answer: no wake word needed, unless the TV or music is on.
- **Music** on a speaker in your room goes down to about a third while Sterling listens or talks, then back to where it was. If you change the volume meanwhile, yours stays.
- **Replies** are spoken by Kokoro (`VOICE_NAME`, default `bm_daniel`). While the voice service is running it also speaks answers to questions typed on the wall, and reminders (not at night). Phone chats are never spoken.
- **Safety:** anyone can talk to the room, so spoken requests can't propose upgrades.
- Settings (all optional) are in `.env.example` under Voice. Log: `docker logs -f sterling-voice` (shows what it heard and how long each step took).

---

## Spotify

The HomePod can't be a Spotify Connect speaker, so **Music Assistant** (the `music-assistant` container) plays Spotify and streams it to the HomePod over AirPlay. Needs Spotify **Premium**.
1. Open `http://sterling.local:8095` and finish its first-run screen.
2. **Settings > Providers > Add > Spotify**: log in with your Spotify account.
3. **Settings > Players**: the HomePod shows up by itself (AirPlay). If it asks for a code, in the Home app set the HomePod's **Allow Speaker & TV Access** to *Everyone on the same network*.
4. In Home Assistant: **Settings > Devices & services**: add **Music Assistant** (it's usually discovered already; the address is `http://localhost:8095`). Give its HomePod player the **Bedroom** area.

Sterling then shows one HomePod tile (Music Assistant's) and Claude gets a `play_music` tool: "play Arctic Monkeys", "play my Discover Weekly", "play something chilled and keep going" (radio). For a song, Claude first sees the versions on Spotify and picks the original (or asks), so it doesn't play a random cover. Play, pause and skip still run instantly.

Sterling remembers the last 500 songs played on the Soundbar and how each started (`played` table in `data/sterling.db`, checked every 30 seconds while music plays), so "what was that song last night?" and "play that one again" work. Music asked for in a private chat is only listed in a private chat.

**The soundbar and a HomePod together, in time:** `docker compose up -d --build both-speakers` adds a second player for the soundbar that Music Assistant can keep in time with an AirPlay speaker. In Home Assistant, put its media player in the Bedroom area, named **Both speakers**, then set `PAIR_PLAYER=` to its entity id and `PAIR_WITH=` to the HomePod's in `.env`. Sterling joins the two each time it plays there, sets both volumes to sound the same (`PAIR_BOOST=` evens out what's left) and pauses the plain Soundbar player. The screens show the one in use, and music stays on it until he asks for the other ("just the soundbar"). Alarms always use the plain player. If Spotify stalls mid-song the two can come back apart: skip, or pause and play, starts them together again.

**Adding to playlists** ("add this to my gym playlist") needs Music Assistant's own token, as Home Assistant can't do it: in Music Assistant, open your user profile and make a long-lived access token, put it in `.env` as `MA_TOKEN=` and run `./deploy/update.sh`. The same token lets Sterling make a playlist, delete one of yours (after you confirm in chat), unlike a song, save or remove albums, follow or unfollow artists, and look up what's new from them. It also lets Sterling read out the queue, clear it (the song playing carries on), remove or skip to a queued song, and move one up to play next; a song Music Assistant has already started loading can't be removed or moved. And it lets Sterling read what's in one of your playlists ("what's in Favourite Songs", "is By the Way in it"): how many songs, the first 30, and a search through all of them. Without it, Sterling doesn't offer any of these. `MA_URL` is only needed if Music Assistant isn't at `http://localhost:8095`.

These need no token: similar songs after the one playing, a sleep timer that pauses the music (it survives a restart), moving music between speakers (once there are two), and your most played songs, counted from Sterling's own history. **Not possible through Music Assistant:** renaming a playlist, Spotify's own top tracks, and what you played in the Spotify app.

---

## Everyday

| Task | Command |
|---|---|
| Update to the latest version | `./deploy/update.sh` |
| See what Sterling is doing | `sudo docker logs -f sterling` |
| Restart everything | `sudo docker compose restart` |
| Is it up? | `curl localhost:8000/api/health` |
| Change PIN, limits, night hours | edit `.env`, then `./deploy/update.sh` |
| Update Home Assistant, Music Assistant or Tailscale | stop it, copy its settings folder, change its version in `docker-compose.yml`, then `./deploy/update.sh` |

**The wall:** the pointer appears when you move the mouse and hides after a few idle seconds. Tiles can be clicked, just like on the phone. Start typing to open a text box: Enter sends it to Sterling (the reply is spoken and shown on the wall), Esc closes it. At night, any click, key or mouse move brightens the screen for 60 seconds.

Your data (chat log, memory facts and rules, reminders, approvals, usage) lives in `data/sterling.db`. Home Assistant's lives in `homeassistant/`. Neither is in git.

**Away from home:** run `./deploy/remote-setup.sh`, open the sign-in link it prints, install Tailscale on your iPhone with the same account, then run it again for the address to open on your phone. Nothing is opened to the internet, and the phone still needs the PIN.

---

## For Claude Code working on this repo

- `core/sterling/`: `main.py` (app + WebSocket + auth), `hub.py` (routing rules, background loop), `fastlane.py` (instant device commands only), `modes.py` (his own modes), `brain.py` (Claude lane: persona, tools, streaming, caching), `memorypass.py` (background memory filing and summary), `proactive.py` (briefing, heads-ups), `journal.py` (the work journal), `audience.py` (who may see or hear what), `privacy.py` (secret filter), `costs.py` (prices), `browser.py` (its Chrome window and what needs a tap), `host.py` (client for `deploy/host-helper.py`), `apps.py` (which app he means), `actions.py` (what Sterling can do), `home.py` (Home Assistant client + demo room), `memory.py` (SQLite).
- `web/`: `wall/`, `phone/`, and what they share in `shared/`: `look.js` (every colour, light, camera and size setting), `accent.js` (the lamp's colour made readable), `views.js` (which of the four views is up), `talk.js` (a conversation on the screen), `scene.js` and `room.js` (the 3D room, drawn only when something changes), `sterling.js` (its shape), `things.js` (the controls up close), `link.js` (WebSocket with reconnect). `classic/` is the old screens, for `LOOK=classic`. Three.js 0.160 is vendored in `web/vendor/three`, so the wall works offline.
- `room/`: builds the 3D room. Nothing about the real one goes in this repo, and a test checks.
- Tests: `cd core && pip install -r requirements-dev.txt && pytest`. Run locally in demo mode: `cd core && uvicorn sterling.main:get_app --factory --port 8000`.
- **No canned answers.** The fast lane is for device commands only. Questions, small talk and anything needing judgement go to Claude; don't add fixed replies (the idea generator is told the same and filters them out).
- **No fixed text about the room.** Devices come from the `STERLING_AREA` area (`home.py`, `Room.devices`), and the tiles, what can be tapped in the room and Claude's tools (`brain.tools_for`) are all built from them. If a device isn't connected, it doesn't exist anywhere.
- **Jobs:** `core/sterling/jobs.py` writes `data/jobs/<id>.json`, and `deploy/jobs.py` runs it (read the top of it for what a job can touch). Its code runs in `deploy/jobs-image`. Tests: `core/tests/test_jobs.py`.
- **Upgrades:** approved changes become jobs in `data/upgrades/<id>.json`, run by `deploy/upgrader.py` (see step 9). `data/change-requests.md` is only a log.
- Tests: `docker build --target test -t sterling-test . && docker run --rm sterling-test`. Browser tests: `core/tests/e2e/run.sh` (phone and wall, fake HA), `run_chat.sh` (chats) and `run_look.sh` (the four views). `LOOK=classic` in front of the first two tests the old screens. Upgrader end to end with a fake claude: `core/tests/e2e/upgrader_e2e.sh`.
- `voice/`: the voice service (`sterling_voice/`: `main.py` turn logic, `audio.py` ALSA, `engines.py` Vosk/Whisper/Kokoro, `text.py`, `listen.py`). It connects to core as device `voice`. Tests: `docker build --target test -t sterling-voice-test voice && docker run --rm sterling-voice-test`.
- Rules: replies go back to the device that asked; the room only speaks for the wall and the voice service; phone chats mirror to the wall silently unless private; who may be given what is decided in `audience.py` and nowhere else, so anything new that's stored carries its marks and anything that reads it says who it's for; anything that spends, sends or goes past a limit goes through approvals.
