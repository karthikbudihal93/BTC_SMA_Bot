# MT5 Algo Bot

Local MetaTrader 5 algo dashboard for BTCUSD and other MT5 symbols.

## Run

```powershell
cd "C:\Vantage_MT5_ServerBot\Vantage MT5 trading"
python .\mt5_bot\app.py
```

Or run directly from this self-contained folder:

```powershell
cd "C:\Vantage_MT5_ServerBot\Vantage MT5 trading\mt5_bot"
python .\app.py
```

Open:

```text
http://127.0.0.1:5050
```

This uses port `5050` so it does not clash with the Nifty bot on `5000`.

## Run Demo Server

```powershell
cd "C:\Vantage_MT5_ServerBot\Vantage MT5 trading\mt5_bot"
.\start-demo.ps1
```

Open demo:

```text
http://127.0.0.1:5050
```

## Live Trading Guard

The bot starts in paper mode. Live order placement is blocked unless `allow_live_trading` is set to `true` in `data/config.json` and the dashboard mode is switched to live.

Default risk rule:

```text
0.5% stop loss, 1:2 take profit
```
