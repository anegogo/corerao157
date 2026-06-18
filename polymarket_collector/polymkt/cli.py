"""Command line interface.

Run with:  python -m polymkt <command> [options]
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from . import __version__
from .api import PolymarketAPI
from .client import Client
from .config import REQUIRED_HOSTS, Config
from .discovery import discover_from_holders, discover_from_trades, seed_from_leaderboard
from .enrich import enrich_many
from .export import export_ranking, export_table_json, export_wallets_txt
from .metrics import compute_all
from .storage import Store
from .watch import watch_feed


def _print_counts(store: Store) -> None:
    c = store.counts()
    print("DB contents: " + ", ".join(f"{k}={v}" for k, v in c.items()), flush=True)


async def cmd_seed(args, cfg: Config, store: Store) -> None:
    async with Client(cfg) as client:
        api = PolymarketAPI(client, cfg)
        n = await seed_from_leaderboard(api, store)
        print(f"Seeded {n} leaderboard entries.")
    _print_counts(store)


async def cmd_discover(args, cfg: Config, store: Store) -> None:
    async with Client(cfg) as client:
        api = PolymarketAPI(client, cfg)
        res = await discover_from_trades(api, store, pages=args.pages, page_size=args.page_size)
        print(f"Discovery: +{res['new_wallets']} wallets, +{res['new_trades']} trades.")
    _print_counts(store)


async def cmd_holders(args, cfg: Config, store: Store) -> None:
    async with Client(cfg) as client:
        api = PolymarketAPI(client, cfg)
        n = await discover_from_holders(api, store, market_count=args.markets,
                                        holders_per_market=args.holders)
        print(f"Holders discovery: +{n} new wallets.")
    _print_counts(store)


async def cmd_enrich(args, cfg: Config, store: Store) -> None:
    if args.address:
        targets = [a.lower() for a in args.address]
    else:
        max_age = args.max_age_hours * 3600 if args.max_age_hours else None
        targets = store.wallets_needing_enrichment(max_age, limit=args.limit)
    if not targets:
        print("No wallets to enrich (all fresh). Use --max-age-hours 0 to force.")
        return
    print(f"Enriching {len(targets)} wallets...")
    async with Client(cfg) as client:
        api = PolymarketAPI(client, cfg)
        await enrich_many(api, store, targets, concurrency=cfg.concurrency,
                          with_activity=not args.no_activity, with_trades=not args.no_trades)
    _print_counts(store)


async def cmd_metrics(args, cfg: Config, store: Store) -> None:
    n = compute_all(store)
    print(f"Computed metrics for {n} wallets.")


async def cmd_export(args, cfg: Config, store: Store) -> None:
    n = export_ranking(store, args.out, limit=args.limit, min_trades=args.min_trades)
    print(f"Wrote ranking ({n} rows) -> {args.out}")
    if args.wallets_txt:
        m = export_wallets_txt(store, args.wallets_txt)
        print(f"Wrote {m} addresses -> {args.wallets_txt}")
    if args.json_table:
        m = export_table_json(store, args.json_table, args.json_out or f"{args.json_table}.json")
        print(f"Wrote {m} rows of '{args.json_table}' -> {args.json_out or args.json_table + '.json'}")


async def cmd_collect(args, cfg: Config, store: Store) -> None:
    """End-to-end: seed -> discover -> holders -> enrich -> metrics -> export."""
    async with Client(cfg) as client:
        api = PolymarketAPI(client, cfg)
        print("[1/6] Seeding from leaderboards...")
        await seed_from_leaderboard(api, store)
        print("[2/6] Discovering from global trade feed...")
        await discover_from_trades(api, store, pages=args.pages, page_size=args.page_size)
        if args.holders:
            print("[3/6] Discovering market holders...")
            await discover_from_holders(api, store, market_count=args.holders)
        else:
            print("[3/6] Skipping holders (use --holders N to enable).")
        targets = store.wallets_needing_enrichment(None, limit=args.enrich_limit)
        print(f"[4/6] Enriching {len(targets)} wallets...")
        await enrich_many(api, store, targets, concurrency=cfg.concurrency)
    print("[5/6] Computing metrics...")
    compute_all(store)
    print("[6/6] Exporting ranking...")
    export_ranking(store, args.out, min_trades=args.min_trades)
    print(f"Done -> {args.out}")
    _print_counts(store)


async def cmd_watch(args, cfg: Config, store: Store) -> None:
    async with Client(cfg) as client:
        api = PolymarketAPI(client, cfg)
        await watch_feed(api, store, interval=args.interval,
                         tracked_only=not args.all, min_usd=args.min_usd)


async def cmd_stats(args, cfg: Config, store: Store) -> None:
    _print_counts(store)
    top = store.conn.execute(
        "SELECT address, copy_score, total_pnl, roi_pct, win_rate, trade_count "
        "FROM wallet_metrics ORDER BY copy_score DESC LIMIT 15"
    ).fetchall()
    if top:
        print("\nTop wallets by copy_score:")
        print(f"  {'address':<44} {'score':>7} {'pnl':>12} {'roi%':>8} {'win':>6} {'trades':>7}")
        for r in top:
            print(f"  {r['address']:<44} {r['copy_score']:>7.2f} {r['total_pnl']:>12.0f} "
                  f"{r['roi_pct']:>8.1f} {r['win_rate']:>6.2f} {r['trade_count']:>7}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="polymkt",
        description="Polymarket wallet data collector for copy-trading research.",
    )
    p.add_argument("--version", action="version", version=f"polymkt {__version__}")
    p.add_argument("--db", help="SQLite path (overrides env).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("seed", help="Seed wallets from leaderboards.")
    sp.set_defaults(func=cmd_seed)

    sp = sub.add_parser("discover", help="Discover wallets/trades from the global feed.")
    sp.add_argument("--pages", type=int, default=50)
    sp.add_argument("--page-size", type=int, default=500)
    sp.set_defaults(func=cmd_discover)

    sp = sub.add_parser("holders", help="Discover wallets from top-market holders.")
    sp.add_argument("--markets", type=int, default=100)
    sp.add_argument("--holders", type=int, default=100)
    sp.set_defaults(func=cmd_holders)

    sp = sub.add_parser("enrich", help="Fetch positions/value/activity/trades per wallet.")
    sp.add_argument("address", nargs="*", help="Specific addresses (default: all stale wallets).")
    sp.add_argument("--limit", type=int, default=None)
    sp.add_argument("--max-age-hours", type=float, default=None,
                    help="Re-enrich wallets older than this (default: only never-enriched).")
    sp.add_argument("--no-activity", action="store_true")
    sp.add_argument("--no-trades", action="store_true")
    sp.set_defaults(func=cmd_enrich)

    sp = sub.add_parser("metrics", help="Compute copy-trade metrics & scores.")
    sp.set_defaults(func=cmd_metrics)

    sp = sub.add_parser("export", help="Export ranking/wallets/table.")
    sp.add_argument("--out", default="copy_targets.csv")
    sp.add_argument("--limit", type=int, default=None)
    sp.add_argument("--min-trades", type=int, default=0)
    sp.add_argument("--wallets-txt", default=None)
    sp.add_argument("--json-table", default=None, help="Dump a whole table to JSON.")
    sp.add_argument("--json-out", default=None)
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("collect", help="Run the full pipeline end-to-end.")
    sp.add_argument("--pages", type=int, default=50)
    sp.add_argument("--page-size", type=int, default=500)
    sp.add_argument("--holders", type=int, default=0, help="If >0, also crawl this many top markets.")
    sp.add_argument("--enrich-limit", type=int, default=None)
    sp.add_argument("--min-trades", type=int, default=1)
    sp.add_argument("--out", default="copy_targets.csv")
    sp.set_defaults(func=cmd_collect)

    sp = sub.add_parser("watch", help="Live-tail the trade feed (copy-trading signal).")
    sp.add_argument("--interval", type=float, default=5.0, help="Seconds between polls.")
    sp.add_argument("--all", action="store_true", help="Show all trades, not just tracked wallets.")
    sp.add_argument("--min-usd", type=float, default=0.0)
    sp.set_defaults(func=cmd_watch)

    sp = sub.add_parser("stats", help="Show DB stats & top wallets.")
    sp.set_defaults(func=cmd_stats)

    return p


def main(argv: list[str] | None = None) -> int:
    cfg = Config.load()
    parser = build_parser()
    args = parser.parse_args(argv)
    if getattr(args, "db", None):
        cfg = Config(**{**cfg.__dict__, "db_path": args.db})

    store = Store(cfg.db_path)
    try:
        asyncio.run(args.func(args, cfg, store))
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
