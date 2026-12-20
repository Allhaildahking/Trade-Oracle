# ruff: noqa: E501
"""Tenant-scoped persistent workspace storage (SQLite locally, PostgreSQL when configured)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
from typing import Any

import psycopg
from psycopg.rows import dict_row


class PostgresConnection:
    """Small DB-API compatibility layer for the app's existing qmark SQL."""

    def __init__(self, connection: psycopg.Connection[Any]) -> None:
        self._connection = connection

    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> Any:
        # Application SQL uses positional qmark placeholders in both backends.
        return self._connection.execute(sql.replace("?", "%s"), parameters)

    def executescript(self, script: str) -> None:
        # The schema contains ordinary DDL statements separated by semicolons.
        for statement in script.split(";"):
            if statement.strip():
                self._connection.execute(statement)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()


def database_url() -> str:
    return os.getenv("DATABASE_URL", "").strip()


def database_path() -> Path:
    raw = os.getenv("TRADE_ORACLE_DATABASE", "data/trade_oracle.sqlite3")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def connect() -> Iterator[Any]:
    url = database_url()
    if not url and os.getenv("APP_ENV", "development").lower() == "production":
        raise RuntimeError(
            "DATABASE_URL is required in production; refusing ephemeral SQLite storage."
        )
    if url:
        db: Any = PostgresConnection(
            psycopg.connect(url, connect_timeout=10, row_factory=dict_row)
        )
    else:
        db = sqlite3.connect(database_path(), timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA busy_timeout=15000")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def is_integrity_error(exc: Exception) -> bool:
    """Recognize uniqueness/foreign-key violations from either supported backend."""
    return isinstance(exc, (sqlite3.IntegrityError, psycopg.IntegrityError))


def initialize_database() -> None:
    schema = """
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,expires_at TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS sessions_user_idx ON sessions(user_id);
        CREATE TABLE IF NOT EXISTS research_projects(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,name TEXT NOT NULL,description TEXT NOT NULL DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS projects_user_idx ON research_projects(user_id,updated_at);
        CREATE TABLE IF NOT EXISTS research_artifacts(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,project_id TEXT REFERENCES research_projects(id) ON DELETE SET NULL,kind TEXT NOT NULL,title TEXT NOT NULL,payload_json TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS vibe_research_jobs(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          kind TEXT NOT NULL,config_json TEXT NOT NULL,status TEXT NOT NULL,
          stdout TEXT NOT NULL DEFAULT '',stderr TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL,started_at TEXT,completed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS vibe_jobs_user_idx ON vibe_research_jobs(user_id,created_at);
        CREATE UNIQUE INDEX IF NOT EXISTS vibe_jobs_single_active ON vibe_research_jobs(kind) WHERE status IN ('queued','running');
        CREATE TABLE IF NOT EXISTS backtest_runs(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,engine TEXT NOT NULL,config_json TEXT NOT NULL,result_json TEXT,status TEXT NOT NULL,created_at TEXT NOT NULL,completed_at TEXT);
        CREATE TABLE IF NOT EXISTS journal_entries(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,entry_json TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS paper_accounts(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,name TEXT NOT NULL,currency TEXT NOT NULL,starting_balance TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS paper_orders(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          account_id TEXT NOT NULL REFERENCES paper_accounts(id) ON DELETE CASCADE,
          symbol TEXT NOT NULL,side TEXT NOT NULL,quantity TEXT NOT NULL,multiplier TEXT NOT NULL,
          entry_price TEXT NOT NULL,stop_loss TEXT NOT NULL,take_profit TEXT NOT NULL,
          exit_price TEXT,realized_pnl TEXT,status TEXT NOT NULL,opened_at TEXT NOT NULL,closed_at TEXT
        );
        CREATE INDEX IF NOT EXISTS paper_orders_account_idx ON paper_orders(account_id,status);
        CREATE TABLE IF NOT EXISTS portfolio_snapshots(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,snapshot_json TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS options_snapshots(id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,snapshot_json TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS strategy_manifests(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          project_id TEXT REFERENCES research_projects(id) ON DELETE SET NULL,
          manifest_json TEXT NOT NULL,dataset_json TEXT NOT NULL,dataset_sha256 TEXT NOT NULL,
          manifest_sha256 TEXT NOT NULL,validation_json TEXT NOT NULL,status TEXT NOT NULL,
          created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS strategy_manifests_user_idx ON strategy_manifests(user_id,created_at);
        CREATE TABLE IF NOT EXISTS paper_strategies(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          manifest_id TEXT NOT NULL REFERENCES strategy_manifests(id) ON DELETE RESTRICT,
          manifest_sha256 TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,
          UNIQUE(user_id,manifest_id)
        );
        CREATE INDEX IF NOT EXISTS paper_strategies_user_idx ON paper_strategies(user_id,created_at);
        CREATE TABLE IF NOT EXISTS paper_strategy_accounts(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          paper_strategy_id TEXT NOT NULL REFERENCES paper_strategies(id) ON DELETE CASCADE,
          account_id TEXT NOT NULL REFERENCES paper_accounts(id) ON DELETE CASCADE,
          state_json TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,
          UNIQUE(paper_strategy_id),UNIQUE(user_id,paper_strategy_id)
        );
        CREATE TABLE IF NOT EXISTS paper_strategy_fills(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          paper_strategy_id TEXT NOT NULL REFERENCES paper_strategies(id) ON DELETE CASCADE,
          account_id TEXT NOT NULL REFERENCES paper_accounts(id) ON DELETE CASCADE,
          symbol TEXT NOT NULL,side TEXT NOT NULL,quantity TEXT NOT NULL,fill_price TEXT NOT NULL,
          notional TEXT NOT NULL,fee TEXT NOT NULL,fill_type TEXT NOT NULL,filled_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS paper_strategy_fills_user_idx
          ON paper_strategy_fills(user_id,paper_strategy_id,filled_at);
        CREATE TABLE IF NOT EXISTS paper_strategy_bars(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          paper_strategy_id TEXT NOT NULL REFERENCES paper_strategies(id) ON DELETE CASCADE,
          symbol TEXT NOT NULL,bar_date TEXT NOT NULL,bar_json TEXT NOT NULL,
          UNIQUE(paper_strategy_id,symbol,bar_date)
        );
        CREATE INDEX IF NOT EXISTS paper_strategy_bars_user_idx
          ON paper_strategy_bars(user_id,paper_strategy_id,bar_date);
        CREATE TABLE IF NOT EXISTS paper_strategy_equity_marks(
          id TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          paper_strategy_id TEXT NOT NULL REFERENCES paper_strategies(id) ON DELETE CASCADE,
          account_id TEXT NOT NULL REFERENCES paper_accounts(id) ON DELETE CASCADE,
          mark_date TEXT NOT NULL,equity TEXT NOT NULL,cash TEXT NOT NULL,
          fees_paid TEXT NOT NULL,benchmark_equity TEXT NOT NULL,
          turnover_notional TEXT NOT NULL,daily_return TEXT NOT NULL,
          benchmark_return TEXT NOT NULL,
          UNIQUE(paper_strategy_id,mark_date)
        );
        CREATE INDEX IF NOT EXISTS paper_strategy_marks_user_idx
          ON paper_strategy_equity_marks(user_id,paper_strategy_id,mark_date);
    """
    with connect() as db:
        db.executescript(schema)
