from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from sqlalchemy.orm import Session, sessionmaker

from agentpost.config import Settings
from agentpost.db.models import Setting, utc_now

GRACE_DAYS = 14
LICENSE_KEY_SETTING = "license_key"
LICENSE_CACHE_SETTING = "license_cache"


@dataclass(frozen=True)
class LicenseStatus:
    tier: Literal["community", "supporter"]
    valid: bool
    cached: bool
    message: str


class LicenseService:
    """Optional, strictly non-blocking Supporter / Pro license checker.

    Core scheduling, MCP, CLI, and platform adapters never depend on this check.
    """

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._session_factory = session_factory
        self._http_client = http_client

    @staticmethod
    def hash_key(key: str) -> str:
        return hashlib.sha256(key.strip().encode("utf-8")).hexdigest()

    def _get_active_key(self) -> str | None:
        if self._settings.license_key:
            return self._settings.license_key.strip()
        with self._session_factory() as db:
            row = db.get(Setting, LICENSE_KEY_SETTING)
            if row and row.value.strip():
                return row.value.strip()
        return None

    def save_key(self, key: str) -> None:
        cleaned = key.strip()
        with self._session_factory() as db:
            row = db.get(Setting, LICENSE_KEY_SETTING)
            if row is None:
                db.add(Setting(key=LICENSE_KEY_SETTING, value=cleaned))
            else:
                row.value = cleaned
                row.updated_at = utc_now()
            db.commit()

    def _read_grace_cache(self, key_hash: str, now: datetime) -> bool:
        with self._session_factory() as db:
            row = db.get(Setting, LICENSE_CACHE_SETTING)
            if row is None or not row.value:
                return False
            try:
                payload = json.loads(row.value)
                if payload.get("key_hash") != key_hash:
                    return False
                validated_at = datetime.fromisoformat(payload["validated_at"])
                if validated_at.tzinfo is None:
                    validated_at = validated_at.replace(tzinfo=UTC)
                return (now - validated_at) <= timedelta(days=GRACE_DAYS)
            except (ValueError, KeyError, TypeError):
                return False

    def _write_grace_cache(self, key_hash: str, now: datetime) -> None:
        payload = json.dumps({"key_hash": key_hash, "validated_at": now.isoformat()})
        with self._session_factory() as db:
            row = db.get(Setting, LICENSE_CACHE_SETTING)
            if row is None:
                db.add(Setting(key=LICENSE_CACHE_SETTING, value=payload))
            else:
                row.value = payload
                row.updated_at = now
            db.commit()

    def get_status(self, *, now: datetime | None = None) -> LicenseStatus:
        current_time = (now or utc_now()).astimezone(UTC)
        key = self._get_active_key()
        if not key:
            return LicenseStatus(
                tier="community",
                valid=False,
                cached=False,
                message="Community edition (all core features enabled).",
            )

        key_hash = self.hash_key(key)
        endpoint = self._settings.license_endpoint
        if not endpoint:
            if self._read_grace_cache(key_hash, current_time):
                return LicenseStatus(
                    tier="supporter",
                    valid=True,
                    cached=True,
                    message="Supporter license active (offline grace cache).",
                )
            return LicenseStatus(
                tier="community",
                valid=False,
                cached=False,
                message="License endpoint not configured; running in community mode.",
            )

        try:
            if self._http_client is not None:
                resp = self._http_client.post(endpoint, json={"key": key}, timeout=5.0)
            else:
                with httpx.Client(timeout=5.0) as client:
                    resp = client.post(endpoint, json={"key": key})

            if resp.status_code == 200:
                data = resp.json()
                is_valid = bool(data.get("valid")) or data.get("status") == "active"
                if is_valid:
                    self._write_grace_cache(key_hash, current_time)
                    return LicenseStatus(
                        tier="supporter",
                        valid=True,
                        cached=False,
                        message="Supporter license active. Thank you for supporting AgentPost!",
                    )
                return LicenseStatus(
                    tier="community",
                    valid=False,
                    cached=False,
                    message="License key was not recognized; running in community mode.",
                )
        except Exception:
            pass

        # Network error or 5xx: fall back gracefully to 14-day local grace cache
        if self._read_grace_cache(key_hash, current_time):
            return LicenseStatus(
                tier="supporter",
                valid=True,
                cached=True,
                message="Supporter license active (14-day offline grace cache).",
            )

        return LicenseStatus(
            tier="community",
            valid=False,
            cached=False,
            message="License server unreachable; running in community mode.",
        )
