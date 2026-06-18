"""Wrappers around Polymarket's public HTTP APIs + normalization helpers.

These endpoints are public and unauthenticated. The exact field set occasionally
changes, so every parser is defensive: it probes a list of likely key names and
silently tolerates missing fields.
"""

from __future__ import annotations

import hashlib
from typing import Any

from .client import Client
from .config import Config


def _first(d: dict[str, Any], *keys: str, default: Any = None) -> Any:
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def _addr(d: dict[str, Any]) -> str | None:
    """Extract a wallet address from any Polymarket record shape."""
    a = _first(d, "proxyWallet", "user", "wallet", "address", "maker", "owner", "account")
    if isinstance(a, dict):
        a = _first(a, "proxyWallet", "address", "id")
    return a.lower() if isinstance(a, str) and a.startswith("0x") else None


def _f(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _i(v: Any) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _hash(*parts: Any) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()


class PolymarketAPI:
    def __init__(self, client: Client, cfg: Config):
        self.c = client
        self.cfg = cfg

    # ------------------------------------------------------------------ #
    # Leaderboard — best seed of high-quality wallets.                   #
    # ------------------------------------------------------------------ #
    async def leaderboard(self, window: str = "all", kind: str = "pnl", limit: int = 100) -> list[dict]:
        """window: day|week|month|all ; kind: pnl|vol."""
        url = f"{self.cfg.lb_api}/leaderboard"
        data = await self.c.get_json(url, {"window": window, "type": kind, "limit": limit})
        rows = data if isinstance(data, list) else (data or {}).get("data", []) if isinstance(data, dict) else []
        out = []
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            addr = _addr(r)
            if addr:
                out.append({
                    "address": addr,
                    "amount": _f(_first(r, "amount", "pnl", "vol", "value")),
                    "pseudonym": _first(r, "pseudonym", "name"),
                    "name": _first(r, "name", "displayName"),
                    "profile_image": _first(r, "profileImage", "image"),
                })
        return out

    # ------------------------------------------------------------------ #
    # Global trades feed — discovery of arbitrary wallets + raw signal.  #
    # ------------------------------------------------------------------ #
    async def trades(self, *, user: str | None = None, market: str | None = None,
                     limit: int = 500, offset: int = 0, taker_only: bool = False) -> list[dict]:
        url = f"{self.cfg.data_api}/trades"
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if user:
            params["user"] = user
        if market:
            params["market"] = market
        if taker_only:
            params["takerOnly"] = "true"
        data = await self.c.get_json(url, params)
        return data if isinstance(data, list) else []

    @staticmethod
    def parse_trade(r: dict[str, Any]) -> dict[str, Any] | None:
        addr = _addr(r)
        if not addr:
            return None
        size = _f(_first(r, "size", "shares")) or 0.0
        price = _f(_first(r, "price")) or 0.0
        ts = _i(_first(r, "timestamp", "time", "matchTime"))
        tx = _first(r, "transactionHash", "txHash", "transaction_hash")
        asset = _first(r, "asset", "tokenId", "token_id")
        side = _first(r, "side")
        rid = _hash(tx, asset, side, size, price, ts, addr)
        return {
            "id": rid,
            "address": addr,
            "tx_hash": tx,
            "side": side,
            "asset": asset,
            "condition_id": _first(r, "conditionId", "condition_id", "market"),
            "outcome": _first(r, "outcome"),
            "outcome_index": _i(_first(r, "outcomeIndex", "outcome_index")),
            "size": size,
            "price": price,
            "usd": size * price,
            "timestamp": ts,
            "title": _first(r, "title", "question"),
            "slug": _first(r, "slug"),
            "event_slug": _first(r, "eventSlug", "event_slug"),
            # carry profile metadata so discovery can enrich the wallet row
            "_pseudonym": _first(r, "pseudonym"),
            "_name": _first(r, "name"),
            "_profile_image": _first(r, "profileImage"),
            "_bio": _first(r, "bio"),
        }

    # ------------------------------------------------------------------ #
    # Per-wallet enrichment.                                              #
    # ------------------------------------------------------------------ #
    async def positions(self, user: str, *, limit: int = 500, size_threshold: float = 0.0) -> list[dict]:
        url = f"{self.cfg.data_api}/positions"
        all_rows: list[dict] = []
        offset = 0
        while True:
            data = await self.c.get_json(url, {
                "user": user, "limit": limit, "offset": offset,
                "sizeThreshold": size_threshold, "sortBy": "CURRENT", "sortDirection": "DESC",
            })
            batch = data if isinstance(data, list) else []
            all_rows.extend(batch)
            if len(batch) < limit:
                break
            offset += limit
            if offset >= 5000:  # safety cap
                break
        return all_rows

    @staticmethod
    def parse_position(addr: str, r: dict[str, Any]) -> dict[str, Any]:
        return {
            "address": addr,
            "asset": _first(r, "asset", "tokenId", "token_id"),
            "condition_id": _first(r, "conditionId", "condition_id"),
            "outcome": _first(r, "outcome"),
            "size": _f(_first(r, "size")),
            "avg_price": _f(_first(r, "avgPrice", "averagePrice")),
            "cur_price": _f(_first(r, "curPrice", "currentPrice")),
            "initial_value": _f(_first(r, "initialValue")),
            "current_value": _f(_first(r, "currentValue")),
            "cash_pnl": _f(_first(r, "cashPnl")),
            "percent_pnl": _f(_first(r, "percentPnl")),
            "realized_pnl": _f(_first(r, "realizedPnl")),
            "percent_realized_pnl": _f(_first(r, "percentRealizedPnl")),
            "total_bought": _f(_first(r, "totalBought")),
            "redeemable": 1 if _first(r, "redeemable") else 0,
            "title": _first(r, "title", "question"),
            "slug": _first(r, "slug"),
            "updated_at": None,  # filled by caller
        }

    async def value(self, user: str) -> float | None:
        url = f"{self.cfg.data_api}/value"
        data = await self.c.get_json(url, {"user": user})
        if isinstance(data, list) and data:
            return _f(_first(data[0], "value", "amount"))
        if isinstance(data, dict):
            return _f(_first(data, "value", "amount"))
        return None

    async def activity(self, user: str, *, limit: int = 500, offset: int = 0) -> list[dict]:
        url = f"{self.cfg.data_api}/activity"
        data = await self.c.get_json(url, {"user": user, "limit": limit, "offset": offset})
        return data if isinstance(data, list) else []

    @staticmethod
    def parse_activity(addr: str, r: dict[str, Any]) -> dict[str, Any]:
        ts = _i(_first(r, "timestamp", "time"))
        tx = _first(r, "transactionHash", "txHash")
        rid = _hash(addr, tx, _first(r, "type"), _first(r, "asset"), ts, _first(r, "size"))
        return {
            "id": rid,
            "address": addr,
            "type": _first(r, "type"),
            "size": _f(_first(r, "size")),
            "usdc_size": _f(_first(r, "usdcSize", "usdc_size")),
            "price": _f(_first(r, "price")),
            "asset": _first(r, "asset"),
            "condition_id": _first(r, "conditionId"),
            "side": _first(r, "side"),
            "outcome": _first(r, "outcome"),
            "title": _first(r, "title"),
            "timestamp": ts,
            "tx_hash": tx,
        }

    # ------------------------------------------------------------------ #
    # Market-level discovery: holders of a given market.                 #
    # ------------------------------------------------------------------ #
    async def holders(self, condition_id: str, limit: int = 100) -> list[str]:
        url = f"{self.cfg.data_api}/holders"
        data = await self.c.get_json(url, {"market": condition_id, "limit": limit})
        out: list[str] = []
        groups = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
        for g in groups:
            if not isinstance(g, dict):
                continue
            for h in g.get("holders", []) if isinstance(g.get("holders"), list) else []:
                a = _addr(h) if isinstance(h, dict) else None
                if a:
                    out.append(a)
        return out

    async def markets(self, *, limit: int = 100, offset: int = 0,
                      active: bool = True, closed: bool = False) -> list[dict]:
        url = f"{self.cfg.gamma_api}/markets"
        data = await self.c.get_json(url, {
            "limit": limit, "offset": offset,
            "active": str(active).lower(), "closed": str(closed).lower(),
            "order": "volume24hr", "ascending": "false",
        })
        return data if isinstance(data, list) else []
