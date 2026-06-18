"""Export collected data to CSV / JSON for downstream copy-trading workflows."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .storage import Store


def export_ranking(store: Store, out_path: str, *, limit: int | None = None,
                   min_trades: int = 0) -> int:
    q = """
        SELECT m.*, w.pseudonym, w.name
        FROM wallet_metrics m
        LEFT JOIN wallets w ON w.address = m.address
        WHERE m.trade_count >= ?
        ORDER BY m.copy_score DESC
    """
    if limit:
        q += f" LIMIT {int(limit)}"
    rows = store.conn.execute(q, (min_trades,)).fetchall()
    if not rows:
        Path(out_path).write_text("", encoding="utf-8")
        return 0
    fields = list(rows[0].keys())
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in fields})
    return len(rows)


def export_table_json(store: Store, table: str, out_path: str) -> int:
    rows = [dict(r) for r in store.conn.execute(f"SELECT * FROM {table}")]
    Path(out_path).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(rows)


def export_wallets_txt(store: Store, out_path: str) -> int:
    addrs = store.all_wallets()
    Path(out_path).write_text("\n".join(addrs), encoding="utf-8")
    return len(addrs)
