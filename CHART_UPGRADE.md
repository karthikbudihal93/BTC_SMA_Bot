# Read-Only Chart Upgrade

Implemented October 21, 2026, by porting the Vantage Gold chart into this bot. Initial implementation left the running server alone; subsequent user-authorized restart is recorded below. No credential operation or live order was performed. Existing unrelated code and configuration changes were preserved.

## Features

- Interactive candles, crosshair, price/time axes, volume and optional MA 9.
- Bid/ask, entry, TP and current broker SL lines. A trailing SL uses the current stop_loss rather than the original fixed_stop_loss.
- Candle refresh every 60 seconds while the page is visible; quote and position levels use normal dashboard polling.
- Zoom/pan, manual refresh, automatic price-level fitting, historical zoom preservation and responsive mobile layout.
- Closed positions remove their levels. Failed chart requests retain the last successful data and show a local warning instead of overwriting risk banners.
- Chart timeframe selection is read-only and does not change strategy settings.

## Feed Handling

BTC uses its own MT5 BTCUSD feed. Canonical chart epochs subtract the configured MT5 server UTC offset; this is a display-only correction, not a change to strategy sessions or signal timing. Volume is tick volume, not exchange-traded volume. Prices remain in BTC quote units, and quantities are labeled lot.

Both feeds display chart time in Asia/Kolkata. The candle endpoint accepts independent timeframe and bounded count (120-1200, default 400). Only available history is displayed; it does not fabricate missing candles or volume. Older running servers can render limited legacy responses but need a restart for the upgraded chart endpoint.

## Local Assets

static/market_chart.js uses locally bundled TradingView Lightweight Charts 5.0.9 and Lucide 0.468.0 toolbar icons. LICENSE, NOTICE and LUCIDE-LICENSE are retained in static/vendor, and TradingView attribution remains visible. Runtime charting does not depend on an external CDN or send broker data to TradingView.

## Validation

28 Python tests passed, including read-only chart timeframe handling, volume, count limits and epoch conversion. Playwright verified nonblank candle/volume pixels, price levels, current trailing SL, live quote updates, zoom preservation, independent timeframes, closed-position cleanup, mobile fit and request-failure recovery. Test routes used synthetic data and rejected order/configuration endpoints.

Deployment update: at the user's request on October 21, 2026, the BTC web server was restarted on port 5050 (new PID 14760). Its new chart template and candle API were confirmed active, including tick volume and canonical epochs. The live browser subsequently displayed BTC bid/ask levels and idle automatic-trading status. No Start/order action was performed. Initial state requests were slow during warm-up; chart data and the dashboard subsequently loaded.
