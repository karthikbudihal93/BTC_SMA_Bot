"""Persistent BUY/SELL observations, independent of order execution."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import sqlite3
import threading
from pathlib import Path

UTC = dt.timezone.utc
RETENTION_SECONDS = 5 * 24 * 60 * 60


def timestamp(value):
    if value is None or str(value) in ("", "NaT", "None"):
        return None
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(float(value), UTC)
        result = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        # Existing candle frames use IST for naive source timestamps.
        if result.tzinfo is None:
            result = result.replace(tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
        return result.astimezone(UTC)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


class SignalHistory:
    def __init__(self, path, clock=None):
        self.path = Path(path)
        self.clock = clock or (lambda: dt.datetime.now(UTC))
        self.last_error = None
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def _now(self):
        return self.clock().astimezone(UTC)

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=2)
        try:
            db.row_factory = sqlite3.Row
            db.execute("""CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY, event_key TEXT NOT NULL UNIQUE,
                observed_epoch REAL NOT NULL, observed_at TEXT NOT NULL,
                candle_time TEXT NOT NULL, symbol TEXT NOT NULL,
                strategy TEXT NOT NULL, strategy_label TEXT NOT NULL,
                timeframe TEXT NOT NULL, side TEXT NOT NULL CHECK(side IN ('BUY','SELL')),
                price REAL, mode TEXT NOT NULL, reason TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS signals_retention ON signals(observed_epoch)")
            return db
        except Exception:
            db.close()
            raise

    def record(self, signal, symbol, strategy, timeframe, mode, candle_time=None):
        # Raw blocked directions, sweep events and auxiliary indicators are not entries.
        side = str(signal.get("combined", "")).upper()
        if side not in ("BUY", "SELL"):
            return False
        now = self._now()
        candle = timestamp(signal.get("signal_candle_time") or signal.get("signal_time") or candle_time)
        if candle is None or candle.timestamp() <= now.timestamp() - RETENTION_SECONDS:
            return False
        strategy = str(signal.get("strategy") or strategy or "unknown")[:100]
        timeframe = str(signal.get("timeframe") or timeframe or "")[:20]
        symbol = str(symbol or "")[:40]
        candle_iso = candle.isoformat()
        key = hashlib.sha256(json.dumps([symbol, strategy, timeframe, side, candle_iso,
                              str(signal.get("signal_source") or "")], separators=(",", ":")).encode()).hexdigest()
        price = signal.get("last_close", signal.get("signal_close"))
        try:
            price = float(price)
            if not math.isfinite(price):
                price = None
        except (ValueError, TypeError):
            price = None
        with self._lock:
            db = self._connect()
            try:
                with db:
                    db.execute("DELETE FROM signals WHERE observed_epoch <= ?", (now.timestamp() - RETENTION_SECONDS,))
                    cursor = db.execute("""INSERT OR IGNORE INTO signals
                        (event_key,observed_epoch,observed_at,candle_time,symbol,strategy,strategy_label,
                         timeframe,side,price,mode,reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (key, now.timestamp(), now.isoformat(), candle_iso, symbol, strategy,
                         str(signal.get("strategy_label") or strategy)[:160], timeframe, side, price,
                         str(mode or "")[:20], str(signal.get("signal_reason") or signal.get("reason") or "")[:2000]))
                    inserted = cursor.rowcount == 1
                self.last_error = None
                return inserted
            finally:
                db.close()

    def prune(self):
        with self._lock:
            db = self._connect()
            try:
                with db:
                    db.execute("DELETE FROM signals WHERE observed_epoch <= ?", (self._now().timestamp() - RETENTION_SECONDS,))
                self.last_error = None
            finally:
                db.close()

    def page(self, page=1, page_size=50, symbol=None, strategy=None, side=None):
        page, page_size = max(1, int(page)), min(200, max(1, int(page_size)))
        if side and side not in ("BUY", "SELL"):
            raise ValueError("Signal must be BUY or SELL")
        now = self._now()
        clauses, args = ["observed_epoch > ?"], [now.timestamp() - RETENTION_SECONDS]
        for column, value in (("symbol", symbol), ("strategy", strategy), ("side", side)):
            if value:
                clauses.append(column + " = ?")
                args.append(value)
        where = " AND ".join(clauses)
        with self._lock:
            db = self._connect()
            try:
                with db:
                    db.execute("DELETE FROM signals WHERE observed_epoch <= ?", (now.timestamp() - RETENTION_SECONDS,))
                    total = db.execute("SELECT COUNT(*) FROM signals WHERE " + where, args).fetchone()[0]
                    pages = max(1, math.ceil(total / page_size))
                    page = min(page, pages)
                    rows = db.execute("SELECT * FROM signals WHERE " + where +
                                      " ORDER BY observed_epoch DESC,id DESC LIMIT ? OFFSET ?",
                                      [*args, page_size, (page - 1) * page_size]).fetchall()
                    options = [dict(row) for row in db.execute(
                        "SELECT DISTINCT strategy,strategy_label FROM signals ORDER BY strategy_label")]
                return {"items": [{k: row[k] for k in row.keys() if k != "event_key"} for row in rows],
                        "page": page, "page_size": page_size, "pages": pages, "total": total,
                        "retention_days": 5, "display_timezone": "Asia/Kolkata",
                        "strategies": options, "logging_error": self.last_error}
            finally:
                db.close()

    def start_cleanup(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def cleanup():
            while not self._stop.is_set():
                try:
                    self.prune()
                except Exception as exc:
                    self.last_error = "Signal history cleanup failed: " + str(exc)
                self._stop.wait(60)

        self._thread = threading.Thread(target=cleanup, name="signal-history-cleanup", daemon=True)
        self._thread.start()

    def stop_cleanup(self):
        self._stop.set()
