import unittest
from copy import deepcopy
from unittest.mock import patch

import app as bot


class DailyLossDisplayTests(unittest.TestCase):
    def test_public_config_contains_current_daily_status_without_config_changes(self):
        cfg = {**deepcopy(bot.DEFAULT_CONFIG), 'daily_stop_loss_limit_usd': 45}
        before = deepcopy(cfg)
        risk = {'blocked': True, 'loss_usd': 72.06, 'limit_usd': 45, 'date': '2026-10-22'}
        with patch.object(bot, 'config', cfg), patch.object(bot, 'daily_stop_loss_status', return_value=risk), \
             patch.object(bot.mt5, 'order_send') as orders:
            result = bot.public_config()
        self.assertEqual(result['daily_stop_loss_status'], risk)
        self.assertEqual(cfg, before)
        orders.assert_not_called()

    def test_state_api_exposes_fresh_risk_independent_of_cached_neutral_signal(self):
        risk = {'blocked': True, 'loss_usd': 72.06, 'limit_usd': 45}
        cached = {'signals': {'combined': 'neutral', 'reason': 'waiting'}, 'running': True}
        with patch.dict(bot.config, bot.DEFAULT_CONFIG, clear=True), \
             patch.object(bot, 'daily_stop_loss_status', return_value=risk), \
             patch.object(bot, 'build_view_state', return_value=cached), \
             patch.object(bot, 'trade_page_response', return_value={'items': []}), \
             patch.object(bot, 'maybe_trade') as trade:
            response = bot.app.test_client().get('/api/state?symbol=BTCUSD')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()['config']['daily_stop_loss_status']['blocked'])
        self.assertEqual(cached['signals']['combined'], 'neutral')
        trade.assert_not_called()


if __name__ == '__main__':
    unittest.main()
