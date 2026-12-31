from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy.orm import Session, sessionmaker

from agentpost.config import Settings
from agentpost.core.validation import validate_iana_timezone
from agentpost.db.models import Setting, utc_now

PREF_TIMEZONE_KEY = "timezone"
PREF_PLAYWRIGHT_HEADLESS_KEY = "playwright_headless"

TimezoneSource = Literal["env", "sqlite", "os", "default"]


@dataclass(frozen=True)
class RuntimePreferences:
    timezone: str
    playwright_headless: bool
    timezone_source: TimezoneSource


def detect_os_iana_timezone() -> str | None:
    """Best-effort detection of the host OS IANA timezone name."""
    local_tz = datetime.now().astimezone().tzinfo
    key = getattr(local_tz, "key", None)
    if isinstance(key, str) and key:
        try:
            ZoneInfo(key)
            return key
        except (ZoneInfoNotFoundError, ValueError):
            pass

    tz_env = os.environ.get("TZ", "").strip()
    if tz_env:
        candidate = tz_env[1:] if tz_env.startswith(":") else tz_env
        try:
            ZoneInfo(candidate)
            return candidate
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return None


class PreferencesService:
    """Resolves and persists zero-terminal runtime preferences in SQLite.

    Timezone precedence:
    1. Explicit ``AGENTPOST_TIMEZONE`` environment variable
    2. SQLite ``settings["timezone"]``
    3. OS-detected IANA timezone
    4. Fallback ``UTC``
    """

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        os_tz_detector: Callable[[], str | None] | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._os_tz_detector = os_tz_detector or detect_os_iana_timezone

    def _get_setting(self, key: str) -> str | None:
        with self._session_factory() as db:
            row = db.get(Setting, key)
            if row is not None and row.value.strip():
                return row.value.strip()
        return None

    def _set_setting(self, key: str, value: str) -> None:
        with self._session_factory() as db:
            row = db.get(Setting, key)
            if row is None:
                db.add(Setting(key=key, value=value, updated_at=utc_now()))
            else:
                row.value = value
                row.updated_at = utc_now()
            db.commit()

    def get_effective(self) -> RuntimePreferences:
        env_tz = os.environ.get("AGENTPOST_TIMEZONE", "").strip()
        if env_tz:
            validate_iana_timezone(env_tz)
            tz_name = env_tz
            tz_source: TimezoneSource = "env"
        else:
            db_tz = self._get_setting(PREF_TIMEZONE_KEY)
            if db_tz:
                try:
                    validate_iana_timezone(db_tz)
                    tz_name = db_tz
                    tz_source = "sqlite"
                except Exception:
                    tz_name = "UTC"
                    tz_source = "default"
            else:
                os_tz = self._os_tz_detector()
                if os_tz:
                    try:
                        validate_iana_timezone(os_tz)
                        tz_name = os_tz
                        tz_source = "os"
                    except Exception:
                        tz_name = "UTC"
                        tz_source = "default"
                else:
                    tz_name = "UTC"
                    tz_source = "default"

        db_headless = self._get_setting(PREF_PLAYWRIGHT_HEADLESS_KEY)
        if db_headless is not None:
            headless = db_headless.lower() in {"1", "true", "yes"}
        else:
            headless = bool(self._settings.playwright_headless)

        return RuntimePreferences(
            timezone=tz_name,
            playwright_headless=headless,
            timezone_source=tz_source,
        )

    def update(
        self,
        *,
        timezone: str | None = None,
        playwright_headless: bool | None = None,
    ) -> RuntimePreferences:
        if timezone is not None:
            cleaned_tz = timezone.strip()
            validate_iana_timezone(cleaned_tz)
            self._set_setting(PREF_TIMEZONE_KEY, cleaned_tz)
        if playwright_headless is not None:
            self._set_setting(
                PREF_PLAYWRIGHT_HEADLESS_KEY,
                "true" if playwright_headless else "false",
            )
        return self.get_effective()
