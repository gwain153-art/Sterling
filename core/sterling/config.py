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
    anthropic_key: str
    model: str
    monthly_token_cap: int
    pin: str
    alert_min_temp: float
    heating_max: float
    night_start: str
    night_end: str
    data_dir: Path
    web_dir: Path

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
        anthropic_key=os.getenv("ANTHROPIC_API_KEY", ""),
        model=os.getenv("STERLING_MODEL", "claude-sonnet-5-5"),
        monthly_token_cap=_int("MONTHLY_TOKEN_CAP", 3_000_000),
        pin=os.getenv("STERLING_PIN", ""),
        alert_min_temp=_float("ALERT_MIN_TEMP", 15.0),
        heating_max=_float("HEATING_MAX", 23.0),
        night_start=os.getenv("NIGHT_START", "22:30"),
        night_end=os.getenv("NIGHT_END", "07:00"),
        data_dir=Path(os.getenv("DATA_DIR", root / "data")),
        web_dir=Path(os.getenv("WEB_DIR", root / "web")),
    )
