"""Settings that apply to every test."""

from types import SimpleNamespace

import pytest
from werkzeug.security import generate_password_hash

from assistant.limits import DAY

HOST_PASSWORD = "test-host-password"
HOST_PASSWORD_HASH = generate_password_hash(HOST_PASSWORD)  # made once: hashing is slow on purpose

# The test property: its slug and the addresses of its guest and host pages
SLUG = "casa-test-abc123"
GUEST = f"/p/{SLUG}"
HOST_GUIDE = f"/host/p/{SLUG}"

TEST_CONFIG = f"""
[[property]]
slug = "{SLUG}"
name = "Casa Test Example"
color = "#2f6f4e"
not_found_message = "Please message the host on Airbnb."
host_contact = "WhatsApp +351 000 000 001"
"""


@pytest.fixture
def data_folder(tmp_path):
    """A data folder like dados/: config.toml with one property and a 2-document guide."""
    folder = tmp_path / "dados"
    documents = folder / "alojamentos" / SLUG / "documentos"
    documents.mkdir(parents=True)
    (documents / "the-house.md").write_text("Wi-Fi password: azulejo2026", encoding="utf-8")
    (documents / "house-rules.md").write_text("Quiet hours from 22:00.", encoding="utf-8")
    (folder / "config.toml").write_text(TEST_CONFIG, encoding="utf-8")
    return folder


@pytest.fixture
def documents_folder(data_folder):
    """The test property's documents folder."""
    return data_folder / "alojamentos" / SLUG / "documentos"


@pytest.fixture
def pinned_limits_clock(monkeypatch):
    """Stop the limits' clock at 00:07:30 UTC: the middle of a 15-minute window, far from the
    start or end of an hour or a day.

    The limits count in fixed windows: failed logins every 15 minutes (xx:00, xx:15, xx:30,
    xx:45), guest questions every hour and every day. With the real clock, a test that crosses
    one of those moments splits its counts between two windows and the block it expects never
    comes. Only assistant/limits.py sees this clock: the rest of the app (for example the
    host's 8-hour session) keeps the real one.
    """
    middle_of_a_window = 1_800_000_000 // DAY * DAY + 7 * 60 + 30
    monkeypatch.setattr("assistant.limits.time", SimpleNamespace(time=lambda: middle_of_a_window))
    return middle_of_a_window


@pytest.fixture(autouse=True)
def no_real_api_key(monkeypatch):
    """Remove the API key during the tests, so no test can ever call the real Gemini API."""
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def no_real_waiting(monkeypatch):
    """New attempts after errors wait 5 s and 10 s: in the tests they do not wait at all."""
    monkeypatch.setattr("assistant.gemini_client.time.sleep", lambda seconds: None)


@pytest.fixture(autouse=True)
def test_settings(monkeypatch):
    """The app refuses to start without these settings, so the tests use fixed ones."""
    monkeypatch.setenv("SECRET_KEY", "test-secret-key")
    monkeypatch.setenv("HOST_PASSWORD_HASH", HOST_PASSWORD_HASH)
    # The limits use their defaults unless a test sets them (never the values in a real .env)
    monkeypatch.delenv("GUEST_QUESTIONS_PER_HOUR", raising=False)
    monkeypatch.delenv("QUESTIONS_PER_DAY", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)           # the defaults, not a real .env
    monkeypatch.delenv("GEMINI_FALLBACK_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MAX_WAIT_SECONDS", raising=False)
    monkeypatch.delenv("SITE_PASSWORD_HASH", raising=False)
    monkeypatch.delenv("CLIENT_IP_HEADER", raising=False)
