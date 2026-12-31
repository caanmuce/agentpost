from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from agentpost.config import Settings
from agentpost.core.license import LicenseService
from agentpost.db.engine import create_db_engine, init_db, make_session_factory
from agentpost.db.models import Setting


@pytest.fixture()
def db_session_factory(tmp_path):
    engine = create_db_engine(f"sqlite:///{tmp_path}/lic.db")
    init_db(engine)
    return make_session_factory(engine)


def test_license_absent_returns_community_without_blocking(tmp_path, db_session_factory):
    settings = Settings(data_dir=tmp_path, license_key=None, license_endpoint=None)
    svc = LicenseService(settings, db_session_factory)
    status = svc.get_status()
    assert status.tier == "community"
    assert status.valid is False
    assert status.cached is False


def test_license_valid_caches_supporter_status(tmp_path, db_session_factory):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"valid": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(
        data_dir=tmp_path,
        license_key="SUPPORTER-SYNTHETIC-KEY",
        license_endpoint="https://license.example.test/validate",
    )
    svc = LicenseService(settings, db_session_factory, http_client=client)
    status = svc.get_status()
    assert status.tier == "supporter"
    assert status.valid is True
    assert status.cached is False


def test_license_http_500_degrades_gracefully_and_respects_14_day_grace_cache(
    tmp_path, db_session_factory
):
    # Seed a valid cache from 3 days ago (within 14-day grace window)
    cached_at = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    with db_session_factory() as db:
        db.add(
            Setting(
                key="license_cache",
                value=json.dumps(
                    {
                        "key_hash": LicenseService.hash_key("SUPPORTER-SYNTHETIC-KEY"),
                        "validated_at": cached_at,
                    }
                ),
            )
        )
        db.commit()

    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Internal Server Error")

    client = httpx.Client(transport=httpx.MockTransport(failing_handler))
    settings = Settings(
        data_dir=tmp_path,
        license_key="SUPPORTER-SYNTHETIC-KEY",
        license_endpoint="https://license.example.test/validate",
    )
    svc = LicenseService(settings, db_session_factory, http_client=client)
    status = svc.get_status()
    assert status.tier == "supporter"
    assert status.valid is True
    assert status.cached is True


def test_license_http_500_without_cache_falls_back_to_community(tmp_path, db_session_factory):
    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="Server down")

    client = httpx.Client(transport=httpx.MockTransport(failing_handler))
    settings = Settings(
        data_dir=tmp_path,
        license_key="SUPPORTER-SYNTHETIC-KEY",
        license_endpoint="https://license.example.test/validate",
    )
    svc = LicenseService(settings, db_session_factory, http_client=client)
    status = svc.get_status()
    assert status.tier == "community"
    assert status.valid is False


def test_license_empty_key_makes_zero_external_http_calls_even_with_endpoint(
    tmp_path, db_session_factory
):
    def forbidden_handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"Unexpected external call to {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(forbidden_handler))
    settings = Settings(
        data_dir=tmp_path,
        license_key="",
        license_endpoint="https://license.example.test/validate",
    )
    svc = LicenseService(settings, db_session_factory, http_client=client)
    status = svc.get_status()
    assert status.tier == "community"
    assert status.valid is False
