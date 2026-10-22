import ast
import datetime as dt
import importlib
import inspect
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from signal_history import SignalHistory, RETENTION_SECONDS

ROOT = Path(__file__).resolve().parents[1]
bot = importlib.import_module("Live_app" if (ROOT / "Live_app.py").exists() else "app")


class SignalHistoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.now = dt.datetime(2026, 10, 22, 8, 0, tzinfo=dt.timezone.utc)
        self.path = Path(self.temp.name) / "signals.sqlite3"
        self.store = SignalHistory(self.path, clock=lambda: self.now)

    def record(self, side="buy", **changes):
        signal = {"combined": side, "strategy": "codex_liquidity_sweep",
                  "strategy_label": "Codex Liquidity Sweep", "last_close": 4100,
                  "signal_time": self.now.isoformat(), "reason": "confirmed"}
        signal.update(changes)
        return self.store.record(signal, "MGC", "liquidity_sweep", "M3", "paper")

    def test_buy_sell_only_no_sweeps_raw_or_auxiliary_signals(self):
        for side in ("neutral", "", "buy_sweep", "sell_sweep"):
            self.assertFalse(self.record(side, raw_combined="buy",
                             events=[{"type": "sell"}], zero_lag={"signal": "buy"}))
        self.assertEqual(self.store.page()["total"], 0)
        self.assertTrue(self.record("buy"))
        self.assertTrue(self.record("sell"))
        self.assertEqual({r["side"] for r in self.store.page()["items"]}, {"BUY", "SELL"})

    def test_dedup_persists_across_restart_and_equivalent_timezones(self):
        self.assertTrue(self.record())
        self.assertFalse(self.record(reason="changed", notification_key="changed"))
        self.store = SignalHistory(self.path, clock=lambda: self.now)
        local = self.now.astimezone(dt.timezone(dt.timedelta(hours=5, minutes=30)))
        self.assertFalse(self.record(signal_time=local.isoformat()))
        self.assertEqual(self.store.page()["total"], 1)

    def test_concurrent_pollers_insert_once(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(lambda _: self.record(), range(40)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(self.store.page()["total"], 1)

    def test_five_day_fifo_boundary_preserves_newer_entries(self):
        old_time = self.now.isoformat()
        self.record()
        self.now += dt.timedelta(days=4)
        self.record("sell")
        self.now += dt.timedelta(days=1)
        self.store.prune()
        rows = self.store.page()["items"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["side"], "SELL")
        self.assertFalse(self.record(signal_time=old_time.replace("+00:00", "Z")
                                    .replace("08:00", "07:59")))
        self.assertEqual(self.store.page()["total"], 1)

    def test_automatic_cleanup_runs_without_dashboard_requests(self):
        self.record()
        self.now += dt.timedelta(days=6)
        cleaned = threading.Event()
        original = self.store.prune
        def prune():
            original()
            cleaned.set()
        with patch.object(self.store, "prune", side_effect=prune):
            self.store.start_cleanup()
            try:
                self.assertTrue(cleaned.wait(2))
            finally:
                self.store.stop_cleanup()
                self.store._thread.join(2)
        self.assertEqual(self.store.page()["total"], 0)

    def test_strategy_symbol_filters_page_order_and_safe_sql(self):
        for i in range(5):
            self.now += dt.timedelta(seconds=1)
            self.record("buy" if i % 2 else "sell",
                        strategy="legacy" if i < 2 else "codex_liquidity_sweep")
        first = self.store.page(page_size=2)
        self.assertEqual(first["total"], 5)
        self.assertEqual(first["pages"], 3)
        self.assertGreater(first["items"][0]["observed_at"], first["items"][1]["observed_at"])
        self.assertEqual(self.store.page(strategy="legacy")["total"], 2)
        self.assertEqual(self.store.page(symbol="BTCUSD")["total"], 0)
        self.assertEqual(self.store.page(strategy="' OR 1=1 --")["total"], 0)
        self.assertEqual(self.store.page(page=100)["page"], 1)
        self.assertEqual(self.store.page(page_size=1000)["page_size"], 200)
        with self.assertRaises(ValueError):
            self.store.page(side="buy_sweep")

    def test_price_sanitization_and_signal_input_not_mutated(self):
        signal = {"combined": "buy", "last_close": float("nan"), "signal_time": self.now.isoformat()}
        original = deepcopy(signal)
        self.store.record(signal, "MGC", "legacy", "M3", "paper")
        self.assertEqual(signal.keys(), original.keys())
        self.assertEqual(signal["combined"], "buy")
        self.assertIsNone(self.store.page()["items"][0]["price"])

    def test_missing_timestamp_is_not_fabricated_on_every_poll(self):
        for _ in range(3):
            self.assertFalse(self.store.record({"combined": "buy"}, "MGC", "legacy", "M3", "paper"))
        self.assertEqual(self.store.page()["total"], 0)

    def test_logging_hook_captures_signal_before_execution_gates(self):
        for name in ("refresh_market_symbol", "preview_market_symbol"):
            tree = ast.parse(inspect.getsource(getattr(bot, name)))
            calls = {node.func.id: node.lineno for node in ast.walk(tree)
                     if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
            self.assertLess(calls["calculate_signal"], calls["record_trade_signal"])
            if "maybe_trade" in calls:
                self.assertLess(calls["record_trade_signal"], calls["maybe_trade"])

    def test_adapter_uses_forming_ema_bar_or_closed_strategy_bar(self):
        times = pd.date_range(self.now, periods=2, freq="3min")
        frame = pd.DataFrame({"time": times})
        with patch.object(bot, "signal_history_store", self.store), patch.dict(bot.config, {"strategy_mode": "ema", "mode": "paper"}):
            bot.record_trade_signal({"combined": "buy", "strategy": "ema"}, frame, "BTCUSD")
            bot.record_trade_signal({"combined": "sell", "strategy": "codex_liquidity_sweep"}, frame, "BTCUSD")
        rows = self.store.page()["items"]
        by_strategy = {row["strategy"]: row["candle_time"] for row in rows}
        self.assertEqual(by_strategy["ema"], times[-1].isoformat())
        self.assertEqual(by_strategy["codex_liquidity_sweep"], times[-2].isoformat())

    def test_disk_error_does_not_escape_into_trade_logic(self):
        frame = pd.DataFrame({"time": [self.now]})
        with patch.object(bot, "signal_history_store") as store:
            store.record.side_effect = OSError("disk full")
            bot.record_trade_signal({"combined": "buy"}, frame, "MGC")
            self.assertIn("disk full", store.last_error)

    def test_api_reads_history_without_broker_or_trading_calls(self):
        self.record()
        with patch.object(bot, "signal_history_store", self.store), \
            patch.object(bot, "mt5_connect") as connect, patch.object(bot, "calculate_signal") as calculate, \
            patch.object(bot, "maybe_trade") as trade:
            client = bot.app.test_client()
            response = client.get("/api/signal_history?symbol=MGC")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["total"], 1)
            self.assertEqual(client.get("/api/signal_history?side=buy_sweep").status_code, 400)
            self.assertEqual(client.get("/api/signal_history?page=abc").status_code, 400)
            connect.assert_not_called()
            calculate.assert_not_called()
            trade.assert_not_called()


if __name__ == "__main__":
    unittest.main()
