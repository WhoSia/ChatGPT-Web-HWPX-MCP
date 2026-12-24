"""Fast, bounded readiness probes for durable stores."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import psycopg


def probe_durable_stores(
    stores: Mapping[str, Any],
    *,
    connect: Callable[..., Any] = psycopg.connect,
    connect_timeout: int = 3,
) -> dict[str, bool]:
    """Probe each distinct configured database once, without aggregate scans.

    A store may expose ``ping()`` (for example the pooled OAuth store). When it
    does, the probe reuses that warm connection instead of opening a new one.
    """
    by_url: dict[str, bool] = {}
    results: dict[str, bool] = {}
    for name, store in stores.items():
        url = str(getattr(store, "database_url", "") or "").strip()
        if not url:
            results[name] = False
            continue
        if url not in by_url:
            ping = getattr(store, "ping", None)
            try:
                if callable(ping):
                    by_url[url] = bool(ping())
                else:
                    with connect(url, connect_timeout=connect_timeout) as conn:
                        row = conn.execute("SELECT 1").fetchone()
                    value = next(iter(row.values())) if isinstance(row, Mapping) else row[0] if row else None
                    by_url[url] = value == 1
            except Exception:
                by_url[url] = False
        results[name] = by_url[url]
    return results
