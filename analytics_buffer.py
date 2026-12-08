"""Batched visitor analytics.

Before: every first page view of every session did append_rows() (one Sheets
write) and then st.cache_data.clear() -> all cached data was thrown away and
the next visitor re-downloaded Price_History.

Now: rows are queued in memory and written in ONE append every
FLUSH_EVERY_SECONDS or FLUSH_EVERY_ROWS, with no cache invalidation.
Worst case on a hard restart: you lose up to ~60 seconds of page-view rows.
"""
from __future__ import annotations

MODULE_VERSION = "5.1"

import threading
import time
from typing import Sequence

from google_sheets_adapter import append_rows

FLUSH_EVERY_SECONDS = 60
FLUSH_EVERY_ROWS = 25
MAX_QUEUE = 2000          # safety valve if Sheets is down

_lock = threading.Lock()
_queue: list[list] = []
_last_flush = time.time()
_headers: Sequence | None = None
_tab = "Visitor_Analytics"


def _flush_locked() -> None:
    global _last_flush
    if not _queue:
        _last_flush = time.time()
        return
    batch = list(_queue)
    try:
        append_rows(_tab, batch, headers=_headers, invalidate=False)
        _queue.clear()
    except Exception:
        # keep rows for the next attempt, but never grow without bound
        if len(_queue) > MAX_QUEUE:
            del _queue[: len(_queue) - MAX_QUEUE]
    _last_flush = time.time()


def enqueue_visit(row: Sequence, headers: Sequence | None = None, tab: str = "Visitor_Analytics") -> None:
    global _headers, _tab
    with _lock:
        _headers, _tab = headers, tab
        _queue.append(list(row))
        due = len(_queue) >= FLUSH_EVERY_ROWS or (time.time() - _last_flush) >= FLUSH_EVERY_SECONDS
        if due:
            _flush_locked()


def flush_now() -> None:
    with _lock:
        _flush_locked()


def pending() -> int:
    with _lock:
        return len(_queue)
