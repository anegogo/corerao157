"""SQLite storage layer: schema, idempotent upserts, and read helpers.

SQLite is used because it is dependency-free, transactional, dedupes cleanly via
primary keys, and scales to millions of rows for this workload.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any, Iterable

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS wallets (
    address        TEXT PRIMARY KEY,
    pseudonym      TEXT,
    name           TEXT,
    bio            TEXT,
    profile_image  TEXT,
    source         TEXT,           -- where we first saw it: leaderboard:pnl, trades-feed, holders, ...
    first_seen     INTEGER,
    last_seen      INTEGER,
    enriched_at    INTEGER         -- last time positions/value/activity were refreshed
);

CREATE TABLE IF NOT EXISTS trades (
    id            TEXT PRIMARY KEY,   -- deterministic hash of the fields below
    address       TEXT NOT NULL,
    tx_hash       TEXT,
    side          TEXT,
    asset         TEXT,
    condition_id  TEXT,
    outcome       TEXT,
    outcome_index INTEGER,
    size          REAL,
    price         REAL,
    usd           REAL,               -- size * price
    timestamp     INTEGER,
    title         TEXT,
    slug          TEXT,
    event_slug    TEXT
);
CREATE INDEX IF NOT EXISTS idx_trades_addr ON trades(address);
CREATE INDEX IF NOT EXISTS idx_trades_ts   ON trades(timestamp);

CREATE TABLE IF NOT EXISTS positions (
    address              TEXT NOT NULL,
    asset                TEXT NOT NULL,
    condition_id         TEXT,
    outcome              TEXT,
    size                 REAL,
    avg_price            REAL,
    cur_price            REAL,
    initial_value        REAL,
    current_value        REAL,
    cash_pnl             REAL,
    percent_pnl          REAL,
    realized_pnl         REAL,
    percent_realized_pnl REAL,
    total_bought         REAL,
    redeemable           INTEGER,
    title                TEXT,
    slug                 TEXT,
    updated_at           INTEGER,
    PRIMARY KEY (address, asset)
);
CREATE INDEX IF NOT EXISTS idx_pos_addr ON positions(address);

CREATE TABLE IF NOT EXISTS portfolio (
    address    TEXT PRIMARY KEY,
    value      REAL,
    updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS activity (
    id           TEXT PRIMARY KEY,
    address      TEXT NOT NULL,
    type         TEXT,
    size         REAL,
    usdc_size    REAL,
    price        REAL,
    asset        TEXT,
    condition_id TEXT,
    side         TEXT,
    outcome      TEXT,
    title        TEXT,
    timestamp    INTEGER,
    tx_hash      TEXT
);
CREATE INDEX IF NOT EXISTS idx_act_addr ON activity(address);

CREATE TABLE IF NOT EXISTS wallet_metrics (
    address           TEXT PRIMARY KEY,
    portfolio_value   REAL,
    realized_pnl      REAL,
    unrealized_pnl    REAL,
    total_pnl         REAL,
    total_invested    REAL,
    roi_pct           REAL,
    open_positions    INTEGER,
    closed_positions  INTEGER,
    win_positions     INTEGER,
    win_rate          REAL,
    trade_count       INTEGER,
    markets_traded    INTEGER,
    total_volume_usd  REAL,
    avg_trade_usd     REAL,
    first_trade_ts    INTEGER,
    last_trade_ts     INTEGER,
    days_active       REAL,
    days_since_last   REAL,
    copy_score        REAL,
    computed_at       INTEGER
);
"""


def now() -> int:
    return int(time.time())


class Store:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ----- wallets -------------------------------------------------------
    def upsert_wallet(self, address: str, *, source: str | None = None,
                      pseudonym: str | None = None, name: str | None = None,
                      bio: str | None = None, profile_image: str | None = None) -> None:
        address = address.lower()
        ts = now()
        self.conn.execute(
            """
            INSERT INTO wallets (address, pseudonym, name, bio, profile_image, source, first_seen, last_seen)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(address) DO UPDATE SET
                pseudonym=COALESCE(excluded.pseudonym, wallets.pseudonym),
                name=COALESCE(excluded.name, wallets.name),
                bio=COALESCE(excluded.bio, wallets.bio),
                profile_image=COALESCE(excluded.profile_image, wallets.profile_image),
                source=COALESCE(wallets.source, excluded.source),
                last_seen=excluded.last_seen
            """,
            (address, pseudonym, name, bio, profile_image, source, ts, ts),
        )

    def mark_enriched(self, address: str) -> None:
        self.conn.execute("UPDATE wallets SET enriched_at=? WHERE address=?", (now(), address.lower()))

    def all_wallets(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT address FROM wallets")]

    def wallets_needing_enrichment(self, max_age_seconds: int | None, limit: int | None = None) -> list[str]:
        q = "SELECT address FROM wallets"
        args: list[Any] = []
        if max_age_seconds is not None:
            q += " WHERE enriched_at IS NULL OR enriched_at < ?"
            args.append(now() - max_age_seconds)
        else:
            q += " WHERE enriched_at IS NULL"
        q += " ORDER BY enriched_at IS NOT NULL, last_seen DESC"
        if limit:
            q += f" LIMIT {int(limit)}"
        return [r[0] for r in self.conn.execute(q, args)]

    # ----- bulk inserts --------------------------------------------------
    def insert_trades(self, rows: Iterable[dict[str, Any]]) -> int:
        cur = self.conn.executemany(
            """
            INSERT OR IGNORE INTO trades
            (id,address,tx_hash,side,asset,condition_id,outcome,outcome_index,
             size,price,usd,timestamp,title,slug,event_slug)
            VALUES (:id,:address,:tx_hash,:side,:asset,:condition_id,:outcome,:outcome_index,
                    :size,:price,:usd,:timestamp,:title,:slug,:event_slug)
            """,
            list(rows),
        )
        return cur.rowcount

    def replace_positions(self, address: str, rows: list[dict[str, Any]]) -> None:
        self.conn.execute("DELETE FROM positions WHERE address=?", (address.lower(),))
        if rows:
            self.conn.executemany(
                """
                INSERT OR REPLACE INTO positions
                (address,asset,condition_id,outcome,size,avg_price,cur_price,initial_value,
                 current_value,cash_pnl,percent_pnl,realized_pnl,percent_realized_pnl,
                 total_bought,redeemable,title,slug,updated_at)
                VALUES (:address,:asset,:condition_id,:outcome,:size,:avg_price,:cur_price,:initial_value,
                        :current_value,:cash_pnl,:percent_pnl,:realized_pnl,:percent_realized_pnl,
                        :total_bought,:redeemable,:title,:slug,:updated_at)
                """,
                rows,
            )

    def upsert_portfolio(self, address: str, value: float) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO portfolio (address,value,updated_at) VALUES (?,?,?)",
            (address.lower(), value, now()),
        )

    def insert_activity(self, rows: Iterable[dict[str, Any]]) -> int:
        cur = self.conn.executemany(
            """
            INSERT OR IGNORE INTO activity
            (id,address,type,size,usdc_size,price,asset,condition_id,side,outcome,title,timestamp,tx_hash)
            VALUES (:id,:address,:type,:size,:usdc_size,:price,:asset,:condition_id,:side,:outcome,:title,:timestamp,:tx_hash)
            """,
            list(rows),
        )
        return cur.rowcount

    def upsert_metrics(self, m: dict[str, Any]) -> None:
        cols = ",".join(m.keys())
        ph = ",".join(f":{k}" for k in m)
        self.conn.execute(f"INSERT OR REPLACE INTO wallet_metrics ({cols}) VALUES ({ph})", m)

    def commit(self) -> None:
        self.conn.commit()

    # ----- stats ---------------------------------------------------------
    def counts(self) -> dict[str, int]:
        out = {}
        for t in ("wallets", "trades", "positions", "portfolio", "activity", "wallet_metrics"):
            out[t] = self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        return out
