# Rolling Trade Signal History

Added 2026-10-22 to the Signals tab. No running server, account, strategy selection,
configuration, trading control or open position was changed during implementation.

## Stored Events

Only the selected strategy's top-level BUY or SELL detector output is recorded.
The hook runs after existing strategy/ATR/session calculation, before execution
gates can neutralize a signal because a position is already held or a daily
entry limit is reached. Sweep events, neutral output, raw directions rejected
by strategy filters, auxiliary Zero Lag/RSI indicators, manual orders and
backtest-generated signals are not included.

Each row stores first-detected wall-clock time (displayed in IST), symbol,
strategy identity/label, timeframe, direction, source candle timestamp, signal
price when available, and paper/live mode. This is a signal observation, not a
fill record or a promise that a trade was taken. Source candle time retains the
detector's timestamp convention; Detected (IST) is the actual observation clock.

Duplicates are identified by symbol, strategy, timeframe, direction, candle
timestamp and signal source. A repeated poll of the same signal does not add
another row, including after a restart. A new candle may produce another row in
a continuously directional strategy such as EMA. EMA's existing forming-candle
behavior is preserved; this feature does not force closed-candle confirmation.
The history does not mutate detector inputs or re-evaluate strategies.

## Retention and Persistence

Database: logs/trade_signals.sqlite3, separate for each bot. SQLite transactions
persist accepted rows. Records expire 120 hours after their first detection.
The oldest rows are deleted on writes, reads, and by a cleanup-only background
worker every 60 seconds while the server runs. Cleanup also runs after restart.
The UI displays newest first; old entries are evicted first (FIFO retention).
There is no permanent backup/export of expired events created by this feature.

The log starts collecting future detector evaluations after server restart.
It does not invent or backfill prior signals, evaluate inactive strategies, or
add a new strategy evaluation/trading loop. A stopped server cannot collect
signals. If automatic trading is paused, collection depends on the bot's existing
refresh/observer paths; cached-state-only polling cannot produce new signals.
Lucid already has its Quantower observer; Gold/BTC need their normal signal engine
or actual market refreshes to evaluate new signals.

## Read-Only API and UI

GET /api/signal_history accepts page, page_size (maximum 200), symbol, strategy
and side (BUY/SELL). SQL parameters are bound. Responses include total, page,
pages, strategy filter options and logging errors. Reading history does not call
a broker, calculate a new signal, or send orders.

The Signals tab has strategy and side filters, manual refresh, 50-row paging and
automatic refresh every 10 seconds while visible. Older strategies remain
filterable until their records expire. A failed history request keeps prior
visible rows and displays an error. Filter/symbol changes cannot be overwritten
by stale responses. The table scrolls horizontally on narrow screens.

Audit write failures are reported separately and do not raise into strategy,
entry, position management or protection code. The API reports unavailable
storage instead of pretending that history is empty.

## Verification and Deployment

The new Python tests cover BUY/SELL-only recording, no sweeps, restart and
concurrent-poll deduplication, FIFO expiry/boundaries, cleanup without requests,
filters/pagination, timestamp selection, price sanitization, no signal mutation,
failure isolation, hook ordering, and read-only API behavior. Synthetic browser
tests check time display, filters, paging, refresh, errors/recovery, stale-response
handling and mobile layout without submitting broker orders.

Full Python suites passed: Gold 102, BTC 40, Lucid 117. New journal desktop/mobile
browser tests passed in all three bots; Lucid strategy-tab regression also passed.

The new backend routes and HTML require a separately authorized/manual server
restart. Existing trading state was not changed for deployment. Restarting a web
server can interrupt bot-managed trailing; do not use a stop-and-close trading
endpoint merely to reload this feature.
