# Sterling

George's room assistant. One brain on the Q558 mini PC, two screens:

- **Wall** (`/wall`): the monitor on the wall. Clock, next event, reminders, lights, music, heating, and the node-network orb that lights up with whatever Sterling touches. Phone chats show here silently. Red means something needs you.
- **Phone** (`/phone`): home (orb, tiles, big ask button) and chat. Inbox for approvals, reminders and the wall's night mode. Private mode keeps chats off the wall.

```
phone ─┐                      ┌─ Home Assistant ── bulb, heating, Spotify, calendar, phone notifications
       ├─ Sterling core :8000 ┤
wall ──┘   (this repo)        └─ Claude API ── anything the fast lane doesn't know
```

**Fast lane:** fixed phrases ("lights off", "lights to 30%", "pause", "heating to 21", "remind me to … in 20 minutes", "what's on tomorrow") run instantly with no AI and no cost. Everything else goes to Claude with tools for the room.

**Safety rules built in:** phones need the PIN; heating above `HEATING_MAX` waits for your tap; Claude stops at `MONTHLY_TOKEN_CAP` tokens a month.

**Not in this version yet:** voice (Jabra, "Hey Sterling", Kokoro), Spotify playing *from* the box, Gmail, browser control, self-upgrades.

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
   - **Spotify**
   - **Hive** or **Google Nest** for the heating
   - optional **Google Calendar**
3. Optional notifications: install the **Home Assistant** app on your iPhone and log in. Your phone shows up as `notify.mobile_app_<name>`.
4. Make a token: click your name (bottom left) > **Security** > **Long-lived access tokens** > Create. Copy it.
5. Edit the settings: `nano .env`
   - `HA_TOKEN=` paste the token
   - `LIGHT_ENTITY`, `HEATING_ENTITY`, `MEDIA_ENTITY`, `CALENDAR_ENTITY`: copy the IDs from **Settings > Entities**
   - `NOTIFY_SERVICE=mobile_app_<name>` (without `notify.`)
6. Save (Ctrl+O, Enter, Ctrl+X) and run `./deploy/update.sh`.

The "Demo mode" badge disappears and the tiles show your real room.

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
If it ever stops (reboot), at the box or over Tailscale SSH run: `tmux new -s claude` then `cd ~/sterling && claude remote-control`.

---

## Everyday

| Task | Command |
|---|---|
| Update to the latest version | `./deploy/update.sh` |
| See what Sterling is doing | `sudo docker logs -f sterling` |
| Restart everything | `sudo docker compose restart` |
| Is it up? | `curl localhost:8000/api/health` |
| Change PIN, limits, night hours | edit `.env`, then `./deploy/update.sh` |

Your data (chat log, reminders, approvals, usage) lives in `data/sterling.db`. Home Assistant's lives in `homeassistant/`. Neither is in git.

**Away from home:** install Tailscale on the Q558 and your iPhone (`curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up`), then use the Q558's Tailscale address in place of the Wi-Fi one. Nothing is opened to the internet.

---

## For Claude Code working on this repo

- `core/sterling/`: `main.py` (app + WebSocket + auth), `hub.py` (routing rules, background loop), `fastlane.py` (fixed phrases), `brain.py` (Claude lane + tools), `actions.py` (what Sterling can do), `home.py` (Home Assistant client + demo room), `memory.py` (SQLite).
- `web/`: `shared/orb.js` (the orb), `shared/link.js` (WebSocket with reconnect), `wall/`, `phone/`. Three.js 0.160 is vendored in `web/vendor/three`, so the wall works offline.
- Tests: `cd core && pip install -r requirements-dev.txt && pytest`. Run locally in demo mode: `cd core && uvicorn sterling.main:get_app --factory --port 8000`.
- **Change requests:** George asks Sterling for changes from his phone; Sterling logs them to its inbox, and approved ones are appended to `data/change-requests.md`. Check that file at the start of a session, build what's unticked, and tick items off when done.
- Sterling only offers controls for devices Home Assistant actually has (`has_light` / `has_heating` / `has_media` on the room); missing ones show "Not set up".
- Rules: replies go back to the device that asked; the room only speaks for the wall (voice); phone chats mirror to the wall silently unless private; anything that spends, sends or goes past a limit goes through approvals.
