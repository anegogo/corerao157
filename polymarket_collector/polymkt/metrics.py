"""Derive copy-trading metrics and a ranking score from collected raw data.

The `copy_score` is a transparent, tunable composite of four factors that matter
when deciding *whom to copy*:

    profitability  — total PnL and ROI (are they actually making money?)
    consistency    — win rate across closed positions (is it luck or skill?)
    activity       — trade count & volume (enough of a sample to trust?)
    recency        — days since last trade (still active / copyable today?)

Each factor is normalized to roughly 0..1 and weighted. Tune WEIGHTS freely.
"""

from __future__ import annotations

import math
import time

from .storage import Store, now

WEIGHTS = {
    "profit": 0.40,
    "consistency": 0.25,
    "activity": 0.20,
    "recency": 0.15,
}


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


def compute_for_wallet(store: Store, address: str) -> dict | None:
    conn = store.conn
    # ---- positions aggregates ----
    prow = conn.execute(
        """
        SELECT
            COALESCE(SUM(realized_pnl),0)               AS realized,
            COALESCE(SUM(cash_pnl),0)                   AS unrealized,
            COALESCE(SUM(total_bought),0)               AS invested,
            SUM(CASE WHEN ABS(COALESCE(size,0))>1e-6 THEN 1 ELSE 0 END)            AS open_pos,
            SUM(CASE WHEN ABS(COALESCE(size,0))<=1e-6 THEN 1 ELSE 0 END)           AS closed_pos,
            SUM(CASE WHEN COALESCE(realized_pnl,0)>0 THEN 1 ELSE 0 END)            AS wins
        FROM positions WHERE address=?
        """,
        (address,),
    ).fetchone()

    pval = conn.execute("SELECT value FROM portfolio WHERE address=?", (address,)).fetchone()
    portfolio_value = float(pval[0]) if pval and pval[0] is not None else 0.0

    trow = conn.execute(
        """
        SELECT COUNT(*) AS n, COUNT(DISTINCT condition_id) AS mkts,
               COALESCE(SUM(usd),0) AS vol, MIN(timestamp) AS first_ts, MAX(timestamp) AS last_ts
        FROM trades WHERE address=?
        """,
        (address,),
    ).fetchone()

    realized = float(prow["realized"] or 0)
    unrealized = float(prow["unrealized"] or 0)
    invested = float(prow["invested"] or 0)
    total_pnl = realized + unrealized
    roi = (total_pnl / invested * 100.0) if invested > 0 else 0.0

    open_pos = int(prow["open_pos"] or 0)
    closed_pos = int(prow["closed_pos"] or 0)
    wins = int(prow["wins"] or 0)
    win_rate = (wins / closed_pos) if closed_pos > 0 else 0.0

    trade_count = int(trow["n"] or 0)
    markets = int(trow["mkts"] or 0)
    volume = float(trow["vol"] or 0)
    avg_trade = (volume / trade_count) if trade_count else 0.0
    first_ts = trow["first_ts"]
    last_ts = trow["last_ts"]

    nowt = now()
    days_active = ((last_ts - first_ts) / 86400.0) if first_ts and last_ts else 0.0
    days_since_last = ((nowt - last_ts) / 86400.0) if last_ts else None

    if trade_count == 0 and open_pos == 0 and closed_pos == 0 and portfolio_value == 0:
        return None  # nothing known about this wallet yet

    # ---- normalized factor scores (0..1) ----
    profit = _sigmoid(total_pnl / 5000.0) * 0.6 + _sigmoid(roi / 50.0) * 0.4
    consistency = win_rate
    activity = _sigmoid((math.log10(trade_count + 1) - 1)) * 0.5 + _sigmoid(volume / 50000.0) * 0.5
    if days_since_last is None:
        recency = 0.0
    else:
        recency = math.exp(-days_since_last / 14.0)  # half-life ~10 days

    score = (
        WEIGHTS["profit"] * profit
        + WEIGHTS["consistency"] * consistency
        + WEIGHTS["activity"] * activity
        + WEIGHTS["recency"] * recency
    ) * 100.0

    return {
        "address": address,
        "portfolio_value": round(portfolio_value, 2),
        "realized_pnl": round(realized, 2),
        "unrealized_pnl": round(unrealized, 2),
        "total_pnl": round(total_pnl, 2),
        "total_invested": round(invested, 2),
        "roi_pct": round(roi, 2),
        "open_positions": open_pos,
        "closed_positions": closed_pos,
        "win_positions": wins,
        "win_rate": round(win_rate, 4),
        "trade_count": trade_count,
        "markets_traded": markets,
        "total_volume_usd": round(volume, 2),
        "avg_trade_usd": round(avg_trade, 2),
        "first_trade_ts": first_ts,
        "last_trade_ts": last_ts,
        "days_active": round(days_active, 2),
        "days_since_last": round(days_since_last, 2) if days_since_last is not None else None,
        "copy_score": round(score, 3),
        "computed_at": nowt,
    }


def compute_all(store: Store) -> int:
    n = 0
    for addr in store.all_wallets():
        m = compute_for_wallet(store, addr)
        if m:
            store.upsert_metrics(m)
            n += 1
    store.commit()
    return n
