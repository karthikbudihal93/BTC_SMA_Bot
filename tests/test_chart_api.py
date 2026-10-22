from copy import deepcopy
import unittest
from unittest.mock import patch
import pandas as pd
import app as bot


class ChartAPITests(unittest.TestCase):
    def setUp(self):
        self.frame = pd.DataFrame({"time": pd.date_range("2026-10-21 06:00", periods=20, freq="3min", tz="UTC"),
            "open": [4100.+i for i in range(20)], "high": [4102.+i for i in range(20)],
            "low": [4099.+i for i in range(20)], "close": [4101.+i for i in range(20)],
            "tick_volume": [100]*20, "volume": [10]*20})

    def test_read_only_timeframe_volume_and_epoch(self):
        cfg = {**deepcopy(bot.DEFAULT_CONFIG), "symbol": "BTCUSD", "broker_provider": "mt5",
               "quantower_contract": "MGCZ6", "mt5_server_utc_offset_hours": 3, "liquidity_timeframe": "M3"}
        before = deepcopy(cfg)
        with patch.object(bot, "config", cfg), patch.object(bot, "mt5_connect", return_value=(True, None)), \
             patch.object(bot, "candles", return_value=self.frame) as candles, patch.object(bot.mt5, "order_send") as orders, bot.app.test_client() as client:
            data = client.get("/api/candles?symbol=BTCUSD&timeframe=M5&count=600").get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(cfg, before)
        self.assertEqual(data["timeframe"], "M5")
        self.assertEqual(data["volume_type"], "tick")
        self.assertEqual(data["candles"][0]["epoch"], int(self.frame.time.iloc[0].timestamp())-10800)
        self.assertEqual(data["candles"][0]["volume"], 100)
        candles.assert_called_once_with("BTCUSD", "M5", 600)
        orders.assert_not_called()

    def test_invalid_timeframe_does_not_fetch_candles(self):
        with patch.object(bot, "mt5_connect", return_value=(True, None)), patch.object(bot, "candles") as candles, bot.app.test_client() as client:
            self.assertEqual(client.get("/api/candles?timeframe=INVALID").status_code, 400)
        candles.assert_not_called()

    def test_native_count_is_bounded(self):
        with patch.object(bot, "mt5_connect", return_value=(True, None)), patch.object(bot, "candles", return_value=self.frame) as candles, bot.app.test_client() as client:
            self.assertEqual(client.get("/api/candles?symbol=BTCUSD&timeframe=M3&count=999999").status_code, 200)
            self.assertEqual(candles.call_args.args[-1], 1200)



if __name__ == "__main__":
    unittest.main()
