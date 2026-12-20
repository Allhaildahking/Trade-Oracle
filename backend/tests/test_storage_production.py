"""Production storage must never silently fall back to ephemeral SQLite."""

from __future__ import annotations

import pytest

from app.storage import connect


def test_production_requires_database_url(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("TRADE_ORACLE_DATABASE", str(tmp_path / "ephemeral.sqlite3"))

    with pytest.raises(RuntimeError, match="DATABASE_URL is required in production"):
        with connect():
            pass
