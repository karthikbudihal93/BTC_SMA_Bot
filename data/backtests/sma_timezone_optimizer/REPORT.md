# SMA Timezone Optimizer

Generated: 2026-07-06T03:36:44

## Dataset

- Source: `C:\Users\Admin\Documents\Vantage MT5 trading\mt5_bot\data\candles\BTCUSD_M1.csv`
- Candle rows used: 31277
- Date range used: 2026-06-14 10:42:00 to 2026-07-06 04:37:00 IST
- Strategy: SMA close source, offset 0, M1 candles, next-open entry after confirmation candle.
- Sessions from image: Asian 04:00-00:59, London 13:00-23:59, New York 00:00-03:00.
- Lot size: 0.3
- Starting capital: 1000.0
- Commission model: 4.5 per completed trade.
- Slippage ticks: 0

## Sweep

- Timezones: UTC, Exchange Server, India (IST), New York, London, Frankfurt, Zurich, Dubai, Singapore, Hong Kong, Shanghai, Tokyo, Sydney, Wellington
- SMA lengths: [50, 75, 100, 150, 200]
- Confirm points: [50]
- TP points: [300, 400, 500, 600, 800]
- SL points: [75, 100, 125, 150, 200]
- Trailing SL points: [0, 100, 150, 200]
- Cooldown minutes: [0, 20, 40, 60, 120]
- Total combinations: 35000
- Robust threshold: 20 trades

## Best Overall

{
  "timezone": "Exchange Server",
  "sma_length": 75,
  "confirm_points": 50,
  "tp_points": 800,
  "sl_points": 200,
  "trailing_points": 0,
  "cooldown_minutes": 0,
  "trades": 137,
  "wins": 40,
  "losses": 97,
  "win_rate": 29.2,
  "net_pnl": 3163.5,
  "return_pct": 316.35,
  "max_drawdown": 1228.5,
  "max_drawdown_pct": 122.85,
  "profit_factor": 1.51,
  "expectancy": 23.09,
  "avg_win": 235.5,
  "avg_loss": -64.5,
  "total_commission": 616.5,
  "final_capital": 4163.5
}

## Best Robust

{
  "timezone": "Exchange Server",
  "sma_length": 75,
  "confirm_points": 50,
  "tp_points": 800,
  "sl_points": 200,
  "trailing_points": 0,
  "cooldown_minutes": 0,
  "trades": 137,
  "wins": 40,
  "losses": 97,
  "win_rate": 29.2,
  "net_pnl": 3163.5,
  "return_pct": 316.35,
  "max_drawdown": 1228.5,
  "max_drawdown_pct": 122.85,
  "profit_factor": 1.51,
  "expectancy": 23.09,
  "avg_win": 235.5,
  "avg_loss": -64.5,
  "total_commission": 616.5,
  "final_capital": 4163.5
}

## Worst Overall

{
  "timezone": "Tokyo",
  "sma_length": 150,
  "confirm_points": 50,
  "tp_points": 800,
  "sl_points": 200,
  "trailing_points": 200,
  "cooldown_minutes": 40,
  "trades": 51,
  "wins": 11,
  "losses": 40,
  "win_rate": 21.57,
  "net_pnl": -1064.48,
  "return_pct": -106.45,
  "max_drawdown": 1146.63,
  "max_drawdown_pct": 114.66,
  "profit_factor": 0.41,
  "expectancy": -20.87,
  "avg_win": 66.76,
  "avg_loss": -44.97,
  "total_commission": 229.5,
  "final_capital": -64.48
}

## Top Robust Combinations

| timezone | sma_length | confirm_points | tp_points | sl_points | trailing_points | cooldown_minutes | trades | win_rate | net_pnl | max_drawdown | profit_factor | expectancy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Exchange Server | 75 | 50 | 800 | 200 | 0 | 0 | 137 | 29.2 | 3163.5 | 1228.5 | 1.51 | 23.09 |
| India (IST) | 75 | 50 | 800 | 200 | 0 | 0 | 134 | 29.1 | 3057.0 | 1228.5 | 1.5 | 22.81 |
| UTC | 75 | 50 | 800 | 200 | 0 | 0 | 135 | 28.89 | 2992.5 | 1228.5 | 1.48 | 22.17 |
| Singapore | 75 | 50 | 800 | 200 | 0 | 0 | 135 | 28.89 | 2992.5 | 1228.5 | 1.48 | 22.17 |
| Hong Kong | 75 | 50 | 800 | 200 | 0 | 0 | 135 | 28.89 | 2992.5 | 1228.5 | 1.48 | 22.17 |
| Shanghai | 75 | 50 | 800 | 200 | 0 | 0 | 135 | 28.89 | 2992.5 | 1228.5 | 1.48 | 22.17 |
| Frankfurt | 75 | 50 | 800 | 200 | 0 | 0 | 139 | 28.06 | 2734.5 | 1035.0 | 1.42 | 19.67 |
| Zurich | 75 | 50 | 800 | 200 | 0 | 0 | 139 | 28.06 | 2734.5 | 1035.0 | 1.42 | 19.67 |
| Sydney | 50 | 50 | 800 | 150 | 0 | 60 | 134 | 23.88 | 2487.0 | 964.5 | 1.49 | 18.56 |
| London | 75 | 50 | 800 | 200 | 0 | 0 | 143 | 27.27 | 2476.5 | 1186.5 | 1.37 | 17.32 |
| Sydney | 50 | 50 | 600 | 150 | 0 | 60 | 164 | 28.66 | 2457.0 | 837.0 | 1.42 | 14.98 |
| Sydney | 50 | 50 | 500 | 200 | 0 | 60 | 154 | 38.31 | 2457.0 | 643.5 | 1.4 | 15.95 |
| India (IST) | 75 | 50 | 800 | 200 | 0 | 20 | 125 | 28.0 | 2437.5 | 1099.5 | 1.42 | 19.5 |
| Wellington | 75 | 50 | 800 | 200 | 0 | 0 | 130 | 27.69 | 2415.0 | 1486.5 | 1.4 | 18.58 |
| Sydney | 50 | 50 | 600 | 200 | 0 | 60 | 146 | 33.56 | 2343.0 | 1179.0 | 1.37 | 16.05 |
| India (IST) | 75 | 50 | 400 | 150 | 0 | 40 | 206 | 36.89 | 2343.0 | 445.5 | 1.36 | 11.37 |
| London | 50 | 50 | 800 | 100 | 0 | 120 | 138 | 18.84 | 2259.0 | 828.0 | 1.58 | 16.37 |
| India (IST) | 75 | 50 | 600 | 150 | 0 | 20 | 191 | 27.23 | 2245.5 | 864.0 | 1.33 | 11.76 |
| Sydney | 50 | 50 | 500 | 200 | 200 | 60 | 232 | 44.4 | 2229.06 | 535.29 | 1.45 | 9.61 |
| Sydney | 75 | 50 | 800 | 150 | 0 | 40 | 128 | 23.44 | 2214.0 | 1273.5 | 1.46 | 17.3 |
| New York | 75 | 50 | 800 | 200 | 0 | 0 | 143 | 26.57 | 2176.5 | 1293.0 | 1.32 | 15.22 |
| Sydney | 50 | 50 | 600 | 200 | 200 | 60 | 225 | 43.56 | 2165.49 | 642.36 | 1.45 | 9.62 |
| Singapore | 50 | 50 | 800 | 150 | 0 | 60 | 135 | 22.96 | 2152.5 | 667.5 | 1.42 | 15.94 |
| Hong Kong | 50 | 50 | 800 | 150 | 0 | 60 | 135 | 22.96 | 2152.5 | 667.5 | 1.42 | 15.94 |
| Shanghai | 50 | 50 | 800 | 150 | 0 | 60 | 135 | 22.96 | 2152.5 | 667.5 | 1.42 | 15.94 |

## Worst Combinations

| timezone | sma_length | confirm_points | tp_points | sl_points | trailing_points | cooldown_minutes | trades | win_rate | net_pnl | max_drawdown | profit_factor | expectancy |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Tokyo | 150 | 50 | 800 | 200 | 200 | 40 | 51 | 21.57 | -1064.48 | 1146.63 | 0.41 | -20.87 |
| UTC | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| UTC | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| Exchange Server | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| Exchange Server | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| India (IST) | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| India (IST) | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| New York | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| New York | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| London | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| London | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| Frankfurt | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| Frankfurt | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| Zurich | 150 | 50 | 500 | 200 | 0 | 20 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |
| Zurich | 150 | 50 | 500 | 200 | 0 | 40 | 23 | 8.7 | -1063.5 | 1063.5 | 0.21 | -46.24 |

## Timezone Summary

| timezone | robust_net_pnl | robust_trades | robust_params | best_net_pnl | best_trades | best_params | worst_net_pnl | worst_trades | worst_params |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Exchange Server | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Exchange Server SMA150 C50 TP500 SL200 TR0 CD20 |
| India (IST) | 3057.0 | 134 | TZ=India (IST) SMA75 C50 TP800 SL200 TR0 CD0 | 3057.0 | 134 | TZ=India (IST) SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=India (IST) SMA150 C50 TP500 SL200 TR0 CD20 |
| Hong Kong | 2992.5 | 135 | TZ=Hong Kong SMA75 C50 TP800 SL200 TR0 CD0 | 2992.5 | 135 | TZ=Hong Kong SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Hong Kong SMA150 C50 TP500 SL200 TR0 CD20 |
| Shanghai | 2992.5 | 135 | TZ=Shanghai SMA75 C50 TP800 SL200 TR0 CD0 | 2992.5 | 135 | TZ=Shanghai SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Shanghai SMA150 C50 TP500 SL200 TR0 CD20 |
| Singapore | 2992.5 | 135 | TZ=Singapore SMA75 C50 TP800 SL200 TR0 CD0 | 2992.5 | 135 | TZ=Singapore SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Singapore SMA150 C50 TP500 SL200 TR0 CD20 |
| UTC | 2992.5 | 135 | TZ=UTC SMA75 C50 TP800 SL200 TR0 CD0 | 2992.5 | 135 | TZ=UTC SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=UTC SMA150 C50 TP500 SL200 TR0 CD20 |
| Frankfurt | 2734.5 | 139 | TZ=Frankfurt SMA75 C50 TP800 SL200 TR0 CD0 | 2734.5 | 139 | TZ=Frankfurt SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Frankfurt SMA150 C50 TP500 SL200 TR0 CD20 |
| Zurich | 2734.5 | 139 | TZ=Zurich SMA75 C50 TP800 SL200 TR0 CD0 | 2734.5 | 139 | TZ=Zurich SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Zurich SMA150 C50 TP500 SL200 TR0 CD20 |
| Sydney | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 | -1063.5 | 23 | TZ=Sydney SMA150 C50 TP500 SL200 TR0 CD20 |
| London | 2476.5 | 143 | TZ=London SMA75 C50 TP800 SL200 TR0 CD0 | 2476.5 | 143 | TZ=London SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=London SMA150 C50 TP500 SL200 TR0 CD20 |
| Wellington | 2415.0 | 130 | TZ=Wellington SMA75 C50 TP800 SL200 TR0 CD0 | 2415.0 | 130 | TZ=Wellington SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=Wellington SMA150 C50 TP500 SL200 TR0 CD20 |
| New York | 2176.5 | 143 | TZ=New York SMA75 C50 TP800 SL200 TR0 CD0 | 2176.5 | 143 | TZ=New York SMA75 C50 TP800 SL200 TR0 CD0 | -1063.5 | 23 | TZ=New York SMA150 C50 TP500 SL200 TR0 CD20 |
| Dubai | 2013.0 | 206 | TZ=Dubai SMA75 C50 TP400 SL150 TR0 CD40 | 2013.0 | 206 | TZ=Dubai SMA75 C50 TP400 SL150 TR0 CD40 | -1063.5 | 23 | TZ=Dubai SMA150 C50 TP500 SL200 TR0 CD20 |
| Tokyo | 1947.0 | 204 | TZ=Tokyo SMA75 C50 TP400 SL150 TR0 CD40 | 1947.0 | 204 | TZ=Tokyo SMA75 C50 TP400 SL150 TR0 CD40 | -1064.48 | 51 | TZ=Tokyo SMA150 C50 TP800 SL200 TR200 CD40 |

## SMA Summary

| sma_length | robust_net_pnl | robust_trades | robust_params | best_net_pnl | best_trades | best_params | worst_net_pnl | worst_trades | worst_params |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 75 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | -1062.79 | 175 | TZ=Sydney SMA75 C50 TP300 SL200 TR100 CD40 |
| 50 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 | -1063.5 | 63 | TZ=India (IST) SMA50 C50 TP300 SL200 TR0 CD120 |
| 100 | 1763.72 | 191 | TZ=New York SMA100 C50 TP600 SL150 TR200 CD60 | 1763.72 | 191 | TZ=New York SMA100 C50 TP600 SL150 TR200 CD60 | -1062.0 | 76 | TZ=New York SMA100 C50 TP600 SL200 TR0 CD20 |
| 150 | 1714.5 | 99 | TZ=Wellington SMA150 C50 TP800 SL200 TR0 CD120 | 1714.5 | 99 | TZ=Wellington SMA150 C50 TP800 SL200 TR0 CD120 | -1064.48 | 51 | TZ=Tokyo SMA150 C50 TP800 SL200 TR200 CD40 |
| 200 | 1147.5 | 115 | TZ=Singapore SMA200 C50 TP800 SL150 TR0 CD40 | 1147.5 | 115 | TZ=Singapore SMA200 C50 TP800 SL150 TR0 CD40 | -1063.5 | 23 | TZ=UTC SMA200 C50 TP500 SL200 TR0 CD40 |

## Exit Parameter Summary

### TP

| tp_points | robust_net_pnl | robust_trades | robust_params | best_net_pnl | best_trades | best_params |
| --- | --- | --- | --- | --- | --- | --- |
| 800 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 |
| 500 | 2457.0 | 154 | TZ=Sydney SMA50 C50 TP500 SL200 TR0 CD60 | 2457.0 | 154 | TZ=Sydney SMA50 C50 TP500 SL200 TR0 CD60 |
| 600 | 2457.0 | 164 | TZ=Sydney SMA50 C50 TP600 SL150 TR0 CD60 | 2457.0 | 164 | TZ=Sydney SMA50 C50 TP600 SL150 TR0 CD60 |
| 400 | 2343.0 | 206 | TZ=India (IST) SMA75 C50 TP400 SL150 TR0 CD40 | 2343.0 | 206 | TZ=India (IST) SMA75 C50 TP400 SL150 TR0 CD40 |
| 300 | 1218.91 | 311 | TZ=Dubai SMA75 C50 TP300 SL150 TR200 CD20 | 1218.91 | 311 | TZ=Dubai SMA75 C50 TP300 SL150 TR200 CD20 |

### SL

| sl_points | robust_net_pnl | robust_trades | robust_params | best_net_pnl | best_trades | best_params |
| --- | --- | --- | --- | --- | --- | --- |
| 200 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 |
| 150 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 |
| 100 | 2259.0 | 138 | TZ=London SMA50 C50 TP800 SL100 TR0 CD120 | 2259.0 | 138 | TZ=London SMA50 C50 TP800 SL100 TR0 CD120 |
| 125 | 2017.5 | 170 | TZ=Sydney SMA75 C50 TP800 SL125 TR0 CD20 | 2017.5 | 170 | TZ=Sydney SMA75 C50 TP800 SL125 TR0 CD20 |
| 75 | 1833.0 | 146 | TZ=London SMA50 C50 TP800 SL75 TR0 CD120 | 1833.0 | 146 | TZ=London SMA50 C50 TP800 SL75 TR0 CD120 |

### Trailing SL

| trailing_points | robust_net_pnl | robust_trades | robust_params | best_net_pnl | best_trades | best_params |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 |
| 200 | 2229.06 | 232 | TZ=Sydney SMA50 C50 TP500 SL200 TR200 CD60 | 2229.06 | 232 | TZ=Sydney SMA50 C50 TP500 SL200 TR200 CD60 |
| 150 | 1360.4 | 252 | TZ=Sydney SMA50 C50 TP800 SL150 TR150 CD60 | 1360.4 | 252 | TZ=Sydney SMA50 C50 TP800 SL150 TR150 CD60 |
| 100 | -99.96 | 188 | TZ=Frankfurt SMA50 C50 TP800 SL150 TR100 CD120 | -99.96 | 188 | TZ=Frankfurt SMA50 C50 TP800 SL150 TR100 CD120 |

### Cooldown

| cooldown_minutes | robust_net_pnl | robust_trades | robust_params | best_net_pnl | best_trades | best_params |
| --- | --- | --- | --- | --- | --- | --- |
| 0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 | 3163.5 | 137 | TZ=Exchange Server SMA75 C50 TP800 SL200 TR0 CD0 |
| 60 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 | 2487.0 | 134 | TZ=Sydney SMA50 C50 TP800 SL150 TR0 CD60 |
| 20 | 2437.5 | 125 | TZ=India (IST) SMA75 C50 TP800 SL200 TR0 CD20 | 2437.5 | 125 | TZ=India (IST) SMA75 C50 TP800 SL200 TR0 CD20 |
| 40 | 2343.0 | 206 | TZ=India (IST) SMA75 C50 TP400 SL150 TR0 CD40 | 2343.0 | 206 | TZ=India (IST) SMA75 C50 TP400 SL150 TR0 CD40 |
| 120 | 2259.0 | 138 | TZ=London SMA50 C50 TP800 SL100 TR0 CD120 | 2259.0 | 138 | TZ=London SMA50 C50 TP800 SL100 TR0 CD120 |

## Output Files

- `all_combinations.csv`
- `top_robust_combinations.csv`
- `worst_combinations.csv`
- `timezone_summary.csv`
- `sma_summary.csv`
- `tp_summary.csv`
- `sl_summary.csv`
- `trailing_summary.csv`
- `cooldown_summary.csv`
- `best_trades.csv`
