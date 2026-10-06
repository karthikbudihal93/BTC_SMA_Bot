from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


class RealisticBarExitTests(unittest.TestCase):
    def test_long_stop_hit_by_wick_even_when_close_would_recover(self) -> None:
        result = app.realistic_bar_exit("LONG", high=100300, low=99790, stop_loss=99800, take_profit=100500)

        self.assertIsNotNone(result)
        self.assertEqual(result["exit_reason"], "SL")
        self.assertEqual(result["exit_price"], 99800)
        self.assertTrue(result["intrabar_stop"])

    def test_short_stop_hit_by_wick_even_when_close_would_recover(self) -> None:
        result = app.realistic_bar_exit("SHORT", high=100250, low=99900, stop_loss=100200, take_profit=99600)

        self.assertIsNotNone(result)
        self.assertEqual(result["exit_reason"], "SL")
        self.assertEqual(result["exit_price"], 100200)
        self.assertTrue(result["intrabar_stop"])

    def test_same_candle_stop_and_target_uses_conservative_stop_first(self) -> None:
        result = app.realistic_bar_exit("LONG", high=100600, low=99750, stop_loss=99800, take_profit=100500)

        self.assertIsNotNone(result)
        self.assertEqual(result["exit_reason"], "SL")
        self.assertTrue(result["same_bar_sl_tp"])

    def test_trade_survives_when_stop_and_target_are_not_breached(self) -> None:
        result = app.realistic_bar_exit("LONG", high=100250, low=99850, stop_loss=99800, take_profit=100500)

        self.assertIsNone(result)


class KattyyVolumeFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_config = app.config.copy()
        app.config.update(
            {
                "strategy_mode": "kattyy",
                "kattyy_volume_filter_enabled": True,
                "kattyy_volume_filter_window": 10,
                "kattyy_volume_filter_multiplier": 1.5,
                "kattyy_session_filter_enabled": False,
                "atr_period": 2,
                "atr_min_points": 0,
                "atr_min_points_btc": 0,
                "atr_max_points": 1000000,
                "atr_max_points_btc": 1000000,
            }
        )

    def tearDown(self) -> None:
        app.config.clear()
        app.config.update(self.original_config)

    def _frame(self, signal_volume: float) -> pd.DataFrame:
        volumes = [100.0] * 10 + [signal_volume] + [0.0]
        return pd.DataFrame(
            {
                "open": [100.0] * len(volumes),
                "high": [101.0] * len(volumes),
                "low": [99.0] * len(volumes),
                "close": [100.5] * len(volumes),
                "volume": volumes,
            }
        )

    def test_volume_filter_uses_prior_bars_and_allows_threshold_touch(self) -> None:
        raw_signal = {"combined": "buy", "reason": "raw breakout", "strategy": "kattyy"}

        with patch.object(app.kattyy_strategy, "calculate_signal", return_value=raw_signal.copy()):
            signal = app.calculate_signal(self._frame(150.0), "BTCUSD")

        self.assertEqual(signal["combined"], "buy")
        self.assertEqual(signal["volume_gate"], "open")
        self.assertEqual(signal["average_volume"], 100.0)
        self.assertEqual(signal["required_volume"], 150.0)

    def test_volume_filter_blocks_below_prior_average_threshold(self) -> None:
        raw_signal = {"combined": "buy", "reason": "raw breakout", "strategy": "kattyy"}

        with patch.object(app.kattyy_strategy, "calculate_signal", return_value=raw_signal.copy()):
            signal = app.calculate_signal(self._frame(149.0), "BTCUSD")

        self.assertEqual(signal["combined"], "neutral")
        self.assertEqual(signal["raw_combined"], "buy")
        self.assertEqual(signal["volume_gate"], "blocked")


class KattyySessionFilterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_config = app.config.copy()
        app.config.update(
            {
                "kattyy_session_filter_enabled": True,
                "kattyy_session_ist_start": "07:00",
                "kattyy_session_ist_end": "01:00",
            }
        )

    def tearDown(self) -> None:
        app.config.clear()
        app.config.update(self.original_config)

    def test_session_filter_blocks_outside_ist_window(self) -> None:
        signal = {"combined": "buy", "signal_candle_time": "2026-06-12T02:30:00+05:30"}

        allowed, session_time, _ = app.kattyy_session_allows(signal)

        self.assertFalse(allowed)
        self.assertEqual(session_time, "02:30")

    def test_session_filter_allows_inside_overnight_ist_window(self) -> None:
        signal = {"combined": "buy", "signal_candle_time": "2026-06-12T23:30:00+05:30"}

        allowed, session_time, _ = app.kattyy_session_allows(signal)

        self.assertTrue(allowed)
        self.assertEqual(session_time, "23:30")


class Sma50ConfirmationTests(unittest.TestCase):
    def _frame(
        self,
        final_open: float,
        final_close: float,
        cross_close: float = 101.0,
        cross_open: float = 100.0,
    ) -> pd.DataFrame:
        closes = [100.0] * 50 + [cross_close, final_close, final_close]
        opens = [100.0] * 50 + [cross_open, final_open, final_close]
        return pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

    def test_sma_confirm_points_blocks_close_inside_buffer(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}

        signal = app.calculate_sma_signal(self._frame(100.0, 120.0), cfg)

        self.assertEqual(signal["combined"], "neutral")
        self.assertEqual(signal["sma_confirm_points"], 30)

    def test_sma_confirm_points_allows_close_beyond_buffer(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}

        signal = app.calculate_sma_signal(self._frame(100.0, 132.0), cfg)

        self.assertEqual(signal["combined"], "buy")
        self.assertIn("candle closed above SMA + 30 pts", signal["signal_reason"])

    def test_sma_buy_enters_on_cross_candle_when_threshold_reached(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}
        closes = [100.0] * 51 + [132.0, 132.0]
        opens = [100.0] * 51 + [101.0, 132.0]
        frame = pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

        signal = app.calculate_sma_signal(frame, cfg)

        self.assertEqual(signal["combined"], "buy")

    def test_sma_enters_when_later_candle_crosses_and_reaches_threshold(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}

        signal = app.calculate_sma_signal(self._frame(100.0, 132.0, cross_close=100.0), cfg)

        self.assertEqual(signal["combined"], "buy")

    def test_sma_sell_uses_previous_cross_then_red_confirmation(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}

        signal = app.calculate_sma_signal(self._frame(100.0, 68.0, cross_close=99.0), cfg)

        self.assertEqual(signal["combined"], "sell")
        self.assertIn("candle closed below SMA - 30 pts", signal["signal_reason"])

    def test_sma_sell_enters_on_cross_candle_when_threshold_reached(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}
        closes = [100.0] * 51 + [68.0, 68.0]
        opens = [100.0] * 51 + [99.0, 68.0]
        frame = pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

        signal = app.calculate_sma_signal(frame, cfg)

        self.assertEqual(signal["combined"], "sell")

    def test_sma_buy_allows_later_green_after_red_cross_candle(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}

        signal = app.calculate_sma_signal(self._frame(100.0, 132.0, cross_close=101.0, cross_open=102.0), cfg)

        self.assertEqual(signal["combined"], "buy")

    def test_sma_sell_allows_later_red_after_green_cross_candle(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}

        signal = app.calculate_sma_signal(self._frame(100.0, 68.0, cross_close=99.0, cross_open=98.0), cfg)

        self.assertEqual(signal["combined"], "sell")

    def test_sma_buy_setup_waits_until_any_candle_closes_beyond_threshold(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}
        closes = [100.0] * 50 + [101.0, 120.0, 132.0, 132.0]
        opens = [100.0] * 50 + [102.0, 125.0, 140.0, 132.0]
        frame = pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

        signal = app.calculate_sma_signal(frame, cfg)

        self.assertEqual(signal["combined"], "buy")

    def test_sma_buy_setup_can_rearm_after_price_closes_back_below_sma(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}
        closes = [100.0] * 50 + [101.0, 95.0, 132.0, 132.0]
        opens = [100.0] * 50 + [102.0, 100.0, 100.0, 132.0]
        frame = pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

        signal = app.calculate_sma_signal(frame, cfg)

        self.assertEqual(signal["combined"], "buy")

    def test_sma_step_status_resets_opposite_cross_on_new_cross(self) -> None:
        cfg = {"sma_length": 50, "sma_confirm_points": 30, "sma_point_size": 1}
        closes = [100.0] * 50 + [99.0, 101.0, 101.0]
        opens = [100.0] * 50 + [100.0, 100.0, 101.0]
        frame = pd.DataFrame(
            {
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

        signal = app.calculate_sma_signal(frame, cfg)

        self.assertTrue(signal["sma_buy_steps"][0]["ok"])
        self.assertFalse(signal["sma_sell_steps"][0]["ok"])


class SmaRsiReversalTests(unittest.TestCase):
    def setUp(self) -> None:
        app.bot_state["sma_rsi_reversal_state"] = {}

    def _frame(self, signal_open: float, signal_close: float) -> pd.DataFrame:
        times = pd.date_range("2026-01-01 09:00", periods=5, freq="min", tz="Asia/Kolkata")
        opens = [100.0, 100.0, 100.0, signal_open, signal_close]
        closes = [100.0, 100.0, 100.0, signal_close, signal_close]
        return pd.DataFrame(
            {
                "time": times,
                "open": opens,
                "high": [max(o, c) + 1.0 for o, c in zip(opens, closes)],
                "low": [min(o, c) - 1.0 for o, c in zip(opens, closes)],
                "close": closes,
                "volume": [1.0] * len(closes),
            }
        )

    def test_rsi_buy_ready_fires_on_first_bullish_candle_then_consumes(self) -> None:
        cfg = {"sma_rsi_period": 2, "sma_rsi_oversold": 26, "sma_rsi_overbought": 72}
        with patch.object(app, "tradingview_rsi", return_value=pd.Series([50.0, 40.0, 30.0, 25.0])):
            signal = app.calculate_sma_rsi_reversal_signal(self._frame(99.0, 101.0), cfg, "BTCUSD")

        self.assertEqual(signal["combined"], "buy")
        self.assertTrue(signal["rsiBuyReady"])

        app.mark_sma_rsi_signal_consumed(signal, "BTCUSD")
        state = app.sma_rsi_reversal_state("BTCUSD")
        self.assertFalse(state["rsiBuyReady"])

    def test_rsi_sell_ready_fires_on_first_bearish_candle_then_consumes(self) -> None:
        cfg = {"sma_rsi_period": 2, "sma_rsi_oversold": 26, "sma_rsi_overbought": 72}
        with patch.object(app, "tradingview_rsi", return_value=pd.Series([50.0, 60.0, 70.0, 73.0])):
            signal = app.calculate_sma_rsi_reversal_signal(self._frame(101.0, 99.0), cfg, "BTCUSD")

        self.assertEqual(signal["combined"], "sell")
        self.assertTrue(signal["rsiSellReady"])

        app.mark_sma_rsi_signal_consumed(signal, "BTCUSD")
        state = app.sma_rsi_reversal_state("BTCUSD")
        self.assertFalse(state["rsiSellReady"])

    def test_stale_rsi_ready_does_not_fire_without_fresh_cross(self) -> None:
        cfg = {"sma_rsi_period": 2, "sma_rsi_oversold": 26, "sma_rsi_overbought": 72}
        app.update_sma_rsi_reversal_state("BTCUSD", {"rsiSellReady": True, "last_sell_cross_time": "old"})
        with patch.object(app, "tradingview_rsi", return_value=pd.Series([50.0, 60.0, 65.0, 66.0])):
            signal = app.calculate_sma_rsi_reversal_signal(self._frame(101.0, 99.0), cfg, "BTCUSD")

        self.assertEqual(signal["combined"], "neutral")
        state = app.sma_rsi_reversal_state("BTCUSD")
        self.assertFalse(state["rsiSellReady"])

    def test_sma_signal_takes_priority_over_rsi_reversal(self) -> None:
        sma_signal = {
            "combined": "sell",
            "signal_source": "sma",
            "reason": "SMA95 crossed below",
            "signal_candle_time": "2026-01-01T14:36:00+05:30",
        }
        rsi_signal = {
            "combined": "buy",
            "signal_source": "rsi",
            "reason": "RSI crossed below 26",
            "signal_candle_time": "2026-01-01T14:37:00+05:30",
        }

        signal = app.combine_sma_and_rsi_signals(sma_signal, rsi_signal)

        self.assertEqual(signal["combined"], "sell")
        self.assertEqual(signal["signal_source"], "sma")


class Sma50TrailingTests(unittest.TestCase):
    def test_sma_trailing_zero_disables_global_trailing_percent(self) -> None:
        original = dict(app.config)
        try:
            app.config.update(
                {
                    "strategy_mode": "sma50",
                    "sma_trailing_points": 0,
                    "trailing_sl_pct": 60,
                    "trailing_step_points": 0,
                }
            )

            self.assertFalse(app.trailing_enabled())
        finally:
            app.config.clear()
            app.config.update(original)

    def test_sma_trailing_points_enable_sma_trailing(self) -> None:
        original = dict(app.config)
        try:
            app.config.update(
                {
                    "strategy_mode": "sma50",
                    "sma_trailing_points": 40,
                    "trailing_sl_pct": 0,
                    "trailing_step_points": 0,
                }
            )

            self.assertTrue(app.trailing_enabled())
            self.assertFalse(app.trailing_percent_mode())
        finally:
            app.config.clear()
            app.config.update(original)


if __name__ == "__main__":
    unittest.main()
