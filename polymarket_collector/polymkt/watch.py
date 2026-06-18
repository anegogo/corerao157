"""Live trade-feed watcher — the real-time signal source for copy trading.

Polls the global trades endpoint and prints fresh fills. By default it only
surfaces trades from wallets you already track (e.g. your top copy targets),
which is exactly what a copy-trading bot would consume. New trades are also
persisted so the dataset keeps growing while you watch.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

from .api import PolymarketAPI
from .storage import Store


def _fmt_ts(ts: int | None) -> str:
    if not ts:
        return "?"
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%H:%M:%S")


async def watch_feed(api: PolymarketAPI, store: Store, *, interval: float = 5.0,
                     tracked_only: bool = True, min_usd: float = 0.0) -> None:
    tracked = set(store.all_wallets())
    seen_ids: set[str] = set()
    print(f"Watching trade feed (interval={interval}s, tracked_only={tracked_only}, "
          f"tracked_wallets={len(tracked)}). Ctrl-C to stop.", flush=True)

    while True:
        try:
            raw = await api.trades(limit=500, offset=0)
        except Exception as exc:
            print(f"  ! feed error: {exc}", flush=True)
            await asyncio.sleep(interval)
            continue

        fresh = []
        for r in raw:
            t = api.parse_trade(r)
            if not t or t["id"] in seen_ids:
                continue
            seen_ids.add(t["id"])
            fresh.append(t)

        # Persist everything; refresh tracked set with newly seen wallets.
        for t in fresh:
            for k in ("_pseudonym", "_name", "_profile_image", "_bio"):
                t.pop(k, None)
        if fresh:
            store.insert_trades(fresh)
            store.commit()

        for t in sorted(fresh, key=lambda x: x["timestamp"] or 0):
            if tracked_only and t["address"] not in tracked:
                continue
            if (t["usd"] or 0) < min_usd:
                continue
            side = (t["side"] or "?").upper()
            print(f"  {_fmt_ts(t['timestamp'])}  {t['address'][:10]}…  {side:<4} "
                  f"${t['usd']:>10.2f}  @ {t['price']:.3f}  {(t['title'] or '')[:50]}", flush=True)

        if len(seen_ids) > 100_000:  # bound memory
            seen_ids = set(list(seen_ids)[-50_000:])

        await asyncio.sleep(interval)
