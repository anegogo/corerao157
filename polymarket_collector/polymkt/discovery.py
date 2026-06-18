"""Wallet discovery: build the largest possible set of trader addresses.

Three complementary sources are used:
  1. Leaderboards   — curated, high-signal top traders (pnl & volume, all windows).
  2. Global trades  — paginating the firehose surfaces *every* active wallet.
  3. Market holders — top holders of the most active markets.
"""

from __future__ import annotations

import asyncio

from .api import PolymarketAPI
from .storage import Store, now


async def seed_from_leaderboard(api: PolymarketAPI, store: Store) -> int:
    found = 0
    windows = ["day", "week", "month", "all"]
    kinds = ["pnl", "vol"]
    tasks = [api.leaderboard(window=w, kind=k, limit=500) for w in windows for k in kinds]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for res in results:
        if isinstance(res, Exception):
            continue
        for row in res:
            store.upsert_wallet(
                row["address"], source="leaderboard",
                pseudonym=row.get("pseudonym"), name=row.get("name"),
                profile_image=row.get("profile_image"),
            )
            found += 1
    store.commit()
    return found


async def discover_from_trades(api: PolymarketAPI, store: Store, *,
                               pages: int = 50, page_size: int = 500) -> dict[str, int]:
    """Walk the global trade feed, recording every wallet and every trade seen."""
    new_wallets = 0
    new_trades = 0
    seen: set[str] = set(store.all_wallets())
    for page in range(pages):
        raw = await api.trades(limit=page_size, offset=page * page_size)
        if not raw:
            break
        batch = []
        for r in raw:
            t = api.parse_trade(r)
            if not t:
                continue
            addr = t["address"]
            if addr not in seen:
                seen.add(addr)
                new_wallets += 1
            store.upsert_wallet(
                addr, source="trades-feed",
                pseudonym=t.pop("_pseudonym", None), name=t.pop("_name", None),
                profile_image=t.pop("_profile_image", None), bio=t.pop("_bio", None),
            )
            t.pop("_pseudonym", None); t.pop("_name", None)
            t.pop("_profile_image", None); t.pop("_bio", None)
            batch.append(t)
        new_trades += store.insert_trades(batch)
        store.commit()
        print(f"  trades page {page+1}/{pages}: +{len(batch)} trades, "
              f"{new_wallets} new wallets so far", flush=True)
        if len(raw) < page_size:
            break
    return {"new_wallets": new_wallets, "new_trades": new_trades}


async def discover_from_holders(api: PolymarketAPI, store: Store, *,
                                market_count: int = 100, holders_per_market: int = 100) -> int:
    """Pull holders of the most active markets for breadth on illiquid names."""
    markets = await api.markets(limit=market_count, active=True, closed=False)
    cond_ids = []
    for m in markets:
        cid = m.get("conditionId") or m.get("condition_id")
        if cid:
            cond_ids.append(cid)
    seen = set(store.all_wallets())
    new = 0
    results = await asyncio.gather(
        *(api.holders(cid, limit=holders_per_market) for cid in cond_ids),
        return_exceptions=True,
    )
    for res in results:
        if isinstance(res, Exception):
            continue
        for addr in res:
            if addr not in seen:
                seen.add(addr)
                new += 1
            store.upsert_wallet(addr, source="holders")
    store.commit()
    return new
