"""Per-wallet enrichment: positions, portfolio value, activity and full trade history."""

from __future__ import annotations

import asyncio

from .api import PolymarketAPI
from .storage import Store, now


async def enrich_wallet(api: PolymarketAPI, store: Store, address: str, *,
                        with_activity: bool = True, with_trades: bool = True) -> None:
    """Fetch and persist everything we can for a single wallet."""
    pos_raw, val, act_raw = await asyncio.gather(
        api.positions(address),
        api.value(address),
        api.activity(address) if with_activity else _noop(),
    )

    ts = now()
    positions = []
    for r in pos_raw:
        p = api.parse_position(address, r)
        p["updated_at"] = ts
        positions.append(p)
    store.replace_positions(address, positions)

    if val is not None:
        store.upsert_portfolio(address, val)

    if with_activity and act_raw:
        store.insert_activity(api.parse_activity(address, r) for r in act_raw)

    if with_trades:
        trades = await _all_trades(api, address)
        if trades:
            store.insert_trades(trades)

    store.mark_enriched(address)
    store.commit()


async def _all_trades(api: PolymarketAPI, address: str, *, page_size: int = 500,
                      max_pages: int = 40) -> list[dict]:
    out: list[dict] = []
    for page in range(max_pages):
        raw = await api.trades(user=address, limit=page_size, offset=page * page_size)
        if not raw:
            break
        for r in raw:
            t = api.parse_trade(r)
            if not t:
                continue
            for k in ("_pseudonym", "_name", "_profile_image", "_bio"):
                t.pop(k, None)
            out.append(t)
        if len(raw) < page_size:
            break
    return out


async def _noop():
    return []


async def enrich_many(api: PolymarketAPI, store: Store, addresses: list[str], *,
                      concurrency: int = 8, with_activity: bool = True,
                      with_trades: bool = True) -> int:
    sem = asyncio.Semaphore(concurrency)
    done = 0
    total = len(addresses)
    lock = asyncio.Lock()

    async def worker(addr: str):
        nonlocal done
        async with sem:
            try:
                await enrich_wallet(api, store, addr,
                                    with_activity=with_activity, with_trades=with_trades)
            except Exception as exc:  # keep going on per-wallet failures
                print(f"  ! {addr}: {type(exc).__name__}: {exc}", flush=True)
            async with lock:
                done += 1
                if done % 25 == 0 or done == total:
                    print(f"  enriched {done}/{total}", flush=True)

    await asyncio.gather(*(worker(a) for a in addresses))
    return done
