"""Runtime configuration, loaded from environment variables (and optional .env)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv() -> None:
    """Minimal .env loader (no external dependency)."""
    for path in (Path.cwd() / ".env", Path(__file__).resolve().parent.parent / ".env"):
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key, val = key.strip(), val.strip().strip('"').strip("'")
            os.environ.setdefault(key, val)


@dataclass(frozen=True)
class Config:
    data_api: str = "https://data-api.polymarket.com"
    gamma_api: str = "https://gamma-api.polymarket.com"
    clob_api: str = "https://clob.polymarket.com"
    lb_api: str = "https://lb-api.polymarket.com"

    db_path: str = "polymarket.db"
    concurrency: int = 8
    rate_limit: float = 8.0          # requests / second (global token bucket)
    timeout: float = 30.0
    max_retries: int = 5
    user_agent: str = "polymkt-collector/1.0 (+copy-trading-research)"

    @classmethod
    def load(cls) -> "Config":
        _load_dotenv()
        g = os.environ.get
        return cls(
            data_api=g("POLYMKT_DATA_API", cls.data_api),
            gamma_api=g("POLYMKT_GAMMA_API", cls.gamma_api),
            clob_api=g("POLYMKT_CLOB_API", cls.clob_api),
            lb_api=g("POLYMKT_LB_API", cls.lb_api),
            db_path=g("POLYMKT_DB", cls.db_path),
            concurrency=int(g("POLYMKT_CONCURRENCY", cls.concurrency)),
            rate_limit=float(g("POLYMKT_RATE_LIMIT", cls.rate_limit)),
            timeout=float(g("POLYMKT_TIMEOUT", cls.timeout)),
            max_retries=int(g("POLYMKT_MAX_RETRIES", cls.max_retries)),
            user_agent=g("POLYMKT_USER_AGENT", cls.user_agent),
        )


# The hosts that must be reachable (allowlist these in restricted networks).
REQUIRED_HOSTS = [
    "data-api.polymarket.com",
    "gamma-api.polymarket.com",
    "clob.polymarket.com",
    "lb-api.polymarket.com",
]
