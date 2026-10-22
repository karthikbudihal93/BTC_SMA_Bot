"""Render an isolated chart fixture without loading accounts or starting workers."""
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app as bot

cfg = {key: value for key, value in bot.DEFAULT_CONFIG.items()
       if key.startswith(("liquidity_", "sma_", "kattyy_", "codex_", "atr_", "ema_", "rsi_"))}
cfg.update(symbol="BTCUSD", run_scope="BTCUSD", mode="paper", allow_live_trading=False,
           strategy_mode="kattyy", candle_timeframe="M3",
           signal_notifications_enabled=False, volume=.03, volume_btc=.03, volume_xau=1,
           daily_stop_loss_limit_usd=50, broker_provider="mt5", mt5_server_utc_offset_hours=3)
with bot.app.test_client() as client:
    html = client.get("/").get_data(as_text=True)
print(json.dumps({"config": cfg, "html": html, "symbol": "BTCUSD", "lucid": False}))
