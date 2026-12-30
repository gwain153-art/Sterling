"""Settings, read from environment variables (see .env.example)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    ha_url: str
    ha_token: str
    area: str
    light_entity: str
    heating_entity: str
    media_entity: str
    calendar_entity: str
    notify_service: str
    presence_entity: str
    weather_entity: str
    anthropic_key: str
    model: str
    effort: str
    voice_effort: str
    deep_effort: str
    background_model: str
    web_search: bool
    proactive: bool
    proactive_per_hour: int
    ideas_auto: bool
    monthly_token_cap: int
    pin: str
    alert_min_temp: float
    heating_max: float
    night_start: str
    night_end: str
    data_dir: Path
    web_dir: Path
    recall: bool = True            # contextual memory: match facts, past chats and the vault to each message
    vault_dir: Path | None = None  # George's brain vault (markdown), mounted read-only
    vault_quiet: tuple[str, ...] = ()   # words that make a vault note quiet if they're in its path (audience.py)
    embed_models: str | None = None  # where the embedding model is cached
    deep_model: str = "claude-opus-5-5"   # answers while Deep Think is on
    host_socket: Path | None = None  # the host helper (deploy/host-helper.py): restarts, settings, the browser
    browser_cdp: str = "http://127.0.0.1:9333"   # Sterling's own Chrome window, started by the host helper
    look: str = "new"              # which screens to serve: "new", or "classic" for the ones before the 3D room
    ma_url: str = "http://localhost:8095"   # Music Assistant itself: only for changing playlists, the library and the queue, which Home Assistant can't do
    pair_player: str = ""          # a Music Assistant player that plays on two speakers in time ("" for none),
    pair_with: str = ""            # and the player it's joined with, e.g. media_player.bedroom for the HomePod
    pair_boost: int = 0            # added to the joined one's volume, if it's still quieter once matched (see home._other_half)
    ma_token: str = ""             # a long-lived token made in Music Assistant. Empty: none of that

    @property
    def demo(self) -> bool:
        """No Home Assistant configured: run against a fake room."""
        return not (self.ha_url and self.ha_token)


def load_settings() -> Settings:
    root = Path(__file__).resolve().parents[2]
    return Settings(
        ha_url=os.getenv("HA_URL", "").rstrip("/"),
        ha_token=os.getenv("HA_TOKEN", ""),
        # STERLING_AREA: discover every device in this Home Assistant area. Empty: use the *_ENTITY settings.
        area=os.getenv("STERLING_AREA", "").strip(),
        light_entity=os.getenv("LIGHT_ENTITY", "").strip(),
        heating_entity=os.getenv("HEATING_ENTITY", "").strip(),
        media_entity=os.getenv("MEDIA_ENTITY", "").strip(),
        calendar_entity=os.getenv("CALENDAR_ENTITY", ""),
        notify_service=os.getenv("NOTIFY_SERVICE", ""),
        # Optional: George's home/away (person.* or device_tracker.* from the HA iPhone app); found by itself if empty.
        presence_entity=os.getenv("PRESENCE_ENTITY", "").strip(),
        weather_entity=os.getenv("WEATHER_ENTITY", "").strip(),
        anthropic_key=os.getenv("ANTHROPIC_API_KEY", ""),
        model=os.getenv("STERLING_MODEL", "claude-sonnet-5-5"),
        # How hard Sterling thinks before answering in chat: low, medium or high.
        effort=os.getenv("STERLING_EFFORT", "medium").strip() or "medium",
        # Spoken replies are short and waited for in silence: think less, answer sooner (about 1 s sooner to the
        # first word, measured on the Q558). Deep Think is pressed to get the best answer: think more.
        voice_effort=os.getenv("STERLING_VOICE_EFFORT", "low").strip() or "low",
        deep_effort=os.getenv("STERLING_DEEP_EFFORT", "high").strip() or "high",
        # The model for background work (filing facts, summaries, heads-ups). Empty: the same as STERLING_MODEL.
        background_model=os.getenv("STERLING_BACKGROUND_MODEL", "").strip() or os.getenv("STERLING_MODEL", "claude-sonnet-5-5"),
        web_search=os.getenv("WEB_SEARCH", "on").strip().lower() not in ("off", "0", "no", "false"),
        proactive=os.getenv("PROACTIVE", "on").strip().lower() in ("on", "1", "yes", "true"),
        proactive_per_hour=_int("PROACTIVE_PER_HOUR", 3),
        # Upgrade ideas only when George taps "New ideas" (off: never suggested by themselves).
        ideas_auto=os.getenv("IDEAS_AUTO", "on").strip().lower() in ("on", "1", "yes", "true"),
        monthly_token_cap=_int("MONTHLY_TOKEN_CAP", 3_000_000),
        pin=os.getenv("STERLING_PIN", ""),
        alert_min_temp=_float("ALERT_MIN_TEMP", 15.0),
        heating_max=_float("HEATING_MAX", 23.0),
        night_start=os.getenv("NIGHT_START", "22:30"),
        night_end=os.getenv("NIGHT_END", "07:00"),
        data_dir=Path(os.getenv("DATA_DIR", root / "data")),
        web_dir=Path(os.getenv("WEB_DIR", root / "web")),
        recall=os.getenv("RECALL", "on").strip().lower() not in ("off", "0", "no", "false"),
        vault_dir=Path(os.environ["VAULT_DIR"]) if os.getenv("VAULT_DIR", "").strip() else None,
        vault_quiet=tuple(w for w in (x.strip().lower() for x in os.getenv("VAULT_QUIET", "").split(",")) if w),
        embed_models=os.getenv("EMBED_MODELS", "").strip() or None,
        deep_model=os.getenv("STERLING_DEEP_MODEL", "").strip() or "claude-opus-5-5",
        host_socket=Path(os.getenv("DATA_DIR", root / "data")) / "host" / "helper.sock",
        look="classic" if os.getenv("LOOK", "").strip().lower() == "classic" else "new",
        ma_url=os.getenv("MA_URL", "").strip().rstrip("/") or "http://localhost:8095",
        pair_player=os.getenv("PAIR_PLAYER", "").strip(),
        pair_with=os.getenv("PAIR_WITH", "").strip(),
        pair_boost=max(-50, min(50, int(os.getenv("PAIR_BOOST", "").strip() or 0))),
        ma_token=os.getenv("MA_TOKEN", "").strip(),
    )
