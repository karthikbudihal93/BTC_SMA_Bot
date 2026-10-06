"""
Liquidity Sweep + Support Resistance — Python reference implementation
======================================================================

Purpose
-------
This file is a Python reference model of the SIGNAL-GENERATION portion of
Liquidity_Sweep_Final(1).pine.

It is intentionally written as a parity/reference implementation so another
bot implementation can be validated against it. It is NOT a broker/execution
engine and does not implement orders, SL/TP, trailing stops, daily loss limits,
spread handling, or broker minimum-stop rules.

Source:
    Liquidity_Sweep_Final(1).pine
    Pine version in the supplied source: v5

TradingView runtime settings reproduced here:
    Liquidity pivot left  = 15
    Liquidity pivot right = 6
    Pip size              = 0.01
    Minimum break         = 0.1 pips
    Break distance        = 0.001 price units
    Require close-back    = True
    Sweep volume filter   = False
    BUY confirmation      = next candle close > BS candle high
    SELL confirmation     = next candle close < SS candle low

Enabled time restrictions (Asia/Kolkata):
    00:00-04:00
    10:00-11:00
    17:00-18:00

RSI visibility:
    period = 14
    RSI >= 69 -> SELL visibility mode
    RSI <= 30 -> BUY visibility mode
    between thresholds -> retain previous mode
    IMPORTANT: RSI DOES NOT CHANGE raw newBS/newSS/buySignal/sellSignal.
              It only controls showBS_RSI/showSS_RSI/showBUY_RSI/showSELL_RSI.

Pine execution order reproduced:
    1. Calculate liquidity pivot raw values.
    2. Update last confirmed liquidity levels.
    3. Calculate sweep conditions.
    4. Create BS/SS if allowed by time restriction.
    5. Calculate immediate-next-bar BUY/SELL confirmation.
    6. Update RSI visibility mode.
    7. Reset one-bar confirmation state.

Data assumptions
----------------
Input bars must be chronological CLOSED candles. For M3 validation, pass only
closed 3-minute bars. The Pine `barstate.isconfirmed` is therefore represented
by `closed=True` (default).

Expected columns/keys:
    timestamp, open, high, low, close, volume

`timestamp` may be a timezone-aware datetime, a pandas Timestamp, or an ISO
string parseable by pandas. Asia/Kolkata is used for signal restrictions.

Dependencies:
    pandas
    numpy
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Dict, Iterable, List, Optional, Sequence

import numpy as np
import pandas as pd
from zoneinfo import ZoneInfo


# ============================================================================
# CONFIGURATION
# ============================================================================

@dataclass
class PineConfig:
    # Liquidity Sweep settings — taken from the supplied TradingView inputs.
    sweep_lookback: int = 15
    sweep_right: int = 6

    pip_size: float = 0.01
    break_pips: float = 0.1
    require_close_back: bool = True

    use_volume_sweep: bool = False
    sweep_volume_threshold: float = 20.0

    # Signal switches.
    show_sweeps: bool = True
    show_buy_sell: bool = True
    buy_above_bs_high: bool = True
    sell_below_ss_low: bool = True

    # Time restrictions.
    use_time_restrictions: bool = True
    signal_timezone: str = "Asia/Kolkata"

    restriction1_enabled: bool = True
    restriction1: str = "0000-0400"

    restriction2_enabled: bool = True
    restriction2: str = "1000-1100"

    restriction3_enabled: bool = True
    restriction3: str = "1700-1800"

    restriction4_enabled: bool = False
    restriction4: str = "1800-1900"

    restriction5_enabled: bool = False
    restriction5: str = "1900-2000"

    # RSI visibility filter.
    enable_rsi_visibility: bool = True
    rsi_visibility_length: int = 14
    rsi_sell_threshold: float = 69.0
    rsi_buy_threshold: float = 30.0

    @property
    def break_distance(self) -> float:
        return self.pip_size * self.break_pips


# ============================================================================
# PINE-LIKE HELPERS
# ============================================================================

def _to_datetime(value: Any) -> pd.Timestamp:
    """Convert a timestamp to a timezone-aware pandas Timestamp."""
    ts = pd.Timestamp(value)
    if ts.tzinfo is None:
        # For parity tests, naive timestamps are interpreted as Asia/Kolkata.
        ts = ts.tz_localize("Asia/Kolkata")
    return ts


def _in_session(local_time, session: str) -> bool:
    """
    Approximate Pine time(timeframe.period, session, timezone) semantics.

    Sessions are interpreted as [start, end), i.e. start inclusive and end
    exclusive. The configured sessions do not cross midnight.
    """
    start_s, end_s = session.split("-")
    sh, sm = int(start_s[:2]), int(start_s[2:])
    eh, em = int(end_s[:2]), int(end_s[2:])

    start = sh * 60 + sm
    end = eh * 60 + em
    current = local_time.hour * 60 + local_time.minute

    if start <= end:
        return start <= current < end

    # Generic support for sessions crossing midnight.
    return current >= start or current < end


def signal_time_allowed(ts: Any, cfg: PineConfig) -> bool:
    """Equivalent of Pine's `signalTimeAllowed`."""
    if not cfg.use_time_restrictions:
        return True

    ts = _to_datetime(ts)
    local = ts.tz_convert(cfg.signal_timezone)

    sessions = [
        (cfg.restriction1_enabled, cfg.restriction1),
        (cfg.restriction2_enabled, cfg.restriction2),
        (cfg.restriction3_enabled, cfg.restriction3),
        (cfg.restriction4_enabled, cfg.restriction4),
        (cfg.restriction5_enabled, cfg.restriction5),
    ]

    restricted = any(
        enabled and _in_session(local, session)
        for enabled, session in sessions
    )
    return not restricted


# ============================================================================
# PIVOTS
# ============================================================================

def pine_pivot_high(
    highs: Sequence[float],
    index: int,
    left: int,
    right: int,
) -> Optional[float]:
    """
    Return the Pine-style pivot-high value that becomes confirmed on `index`.

    Pine:
        ta.pivothigh(high, left, right)

    At current bar i, the pivot candidate is bar i-right. It needs `left`
    bars before it and `right` bars after it.

    This function uses equality against the window maximum, matching the
    conceptual Pine pivot test. The candidate's source value is returned.
    """
    candidate = index - right
    if candidate - left < 0 or candidate + right >= len(highs):
        return None

    window = np.asarray(highs[candidate - left:candidate + right + 1],
                        dtype=float)
    value = float(highs[candidate])

    if not np.isfinite(value) or np.isnan(window).any():
        return None

    if value == float(np.max(window)):
        return value
    return None


def pine_pivot_low(
    lows: Sequence[float],
    index: int,
    left: int,
    right: int,
) -> Optional[float]:
    """Equivalent companion for Pine `ta.pivotlow(low, left, right)`."""
    candidate = index - right
    if candidate - left < 0 or candidate + right >= len(lows):
        return None

    window = np.asarray(lows[candidate - left:candidate + right + 1],
                        dtype=float)
    value = float(lows[candidate])

    if not np.isfinite(value) or np.isnan(window).any():
        return None

    if value == float(np.min(window)):
        return value
    return None


# ============================================================================
# PINE EMA / RSI HELPERS
# ============================================================================

def pine_ema(values: Sequence[float], length: int) -> np.ndarray:
    """
    Pine-compatible EMA approximation using the standard recursive EMA.

    TradingView initializes EMA from the available history. For validation,
    compare after the warm-up period; this implementation is deterministic.
    """
    arr = np.asarray(values, dtype=float)
    result = np.full(len(arr), np.nan, dtype=float)

    alpha = 2.0 / (length + 1.0)
    prev = np.nan

    for i, x in enumerate(arr):
        if not np.isfinite(x):
            continue

        if not np.isfinite(prev):
            prev = x
        else:
            prev = alpha * x + (1.0 - alpha) * prev

        result[i] = prev

    return result


def pine_rma(values: Sequence[float], length: int) -> np.ndarray:
    """
    Wilder RMA used by TradingView's RSI implementation.

    Seed = SMA of the first `length` valid values, then:
        RMA = (previous * (length - 1) + current) / length
    """
    arr = np.asarray(values, dtype=float)
    out = np.full(len(arr), np.nan, dtype=float)

    if length <= 0:
        raise ValueError("length must be > 0")

    valid_indices = np.where(np.isfinite(arr))[0]
    if len(valid_indices) < length:
        return out

    # RSI normally supplies contiguous valid gains/losses after the first diff.
    first_window_indices = valid_indices[:length]
    seed = float(np.mean(arr[first_window_indices]))
    seed_i = int(first_window_indices[-1])
    out[seed_i] = seed

    prev = seed
    for i in range(seed_i + 1, len(arr)):
        x = arr[i]
        if not np.isfinite(x):
            continue
        prev = (prev * (length - 1) + x) / length
        out[i] = prev

    return out


def pine_rsi(closes: Sequence[float], length: int = 14) -> np.ndarray:
    """
    RSI equivalent in structure to ta.rsi(close, length).

    Uses Wilder's RMA for average gains and average losses.
    """
    close = np.asarray(closes, dtype=float)
    delta = np.full(len(close), np.nan, dtype=float)

    if len(close) > 1:
        delta[1:] = close[1:] - close[:-1]

    gains = np.where(delta > 0, delta, 0.0)
    losses = np.where(delta < 0, -delta, 0.0)

    # First delta is not a real gain/loss observation.
    if len(gains):
        gains[0] = np.nan
        losses[0] = np.nan

    avg_gain = pine_rma(gains, length)
    avg_loss = pine_rma(losses, length)

    rsi = np.full(len(close), np.nan, dtype=float)

    for i in range(len(close)):
        g = avg_gain[i]
        l = avg_loss[i]

        if not np.isfinite(g) or not np.isfinite(l):
            continue

        if l == 0:
            # TradingView RSI reaches 100 when loss average is zero and gain
            # average is positive.
            rsi[i] = 100.0 if g > 0 else 0.0
        else:
            rs = g / l
            rsi[i] = 100.0 - (100.0 / (1.0 + rs))

    return rsi


# ============================================================================
# VOLUME OSCILLATOR
# ============================================================================

def volume_oscillator(volume: Sequence[float]) -> np.ndarray:
    """
    Pine source:
        volumeShort = ta.ema(volume, 5)
        volumeLong  = ta.ema(volume, 10)
        volumeOsc   = volumeLong != 0
                     ? 100 * (volumeShort - volumeLong) / volumeLong
                     : 0
    """
    v = np.asarray(volume, dtype=float)
    short = pine_ema(v, 5)
    long = pine_ema(v, 10)

    out = np.zeros(len(v), dtype=float)
    valid = np.isfinite(short) & np.isfinite(long) & (long != 0)
    out[valid] = 100.0 * (short[valid] - long[valid]) / long[valid]
    return out


# ============================================================================
# SIGNAL ENGINE
# ============================================================================

class LiquiditySweepPineReference:
    """
    Stateful bar-by-bar reference engine.

    Raw signal fields:
        newBS
        newSS
        buySignal
        sellSignal

    RSI visibility fields:
        showBS_RSI
        showSS_RSI
        showBUY_RSI
        showSELL_RSI

    Important:
        The RSI fields do not alter raw signal generation.
    """

    def __init__(self, config: Optional[PineConfig] = None):
        self.cfg = config or PineConfig()

        # Pine `var` state.
        self.last_liquidity_high: Optional[float] = None
        self.last_liquidity_low: Optional[float] = None

        self.bullish_state = 0
        self.bullish_level: Optional[float] = None
        self.bullish_bs_high: Optional[float] = None
        self.bullish_bs_bar: Optional[int] = None

        self.bearish_state = 0
        self.bearish_level: Optional[float] = None
        self.bearish_ss_low: Optional[float] = None
        self.bearish_ss_bar: Optional[int] = None

        # RSI visibility mode:
        # 0 = none established, +1 = BUY mode, -1 = SELL mode.
        self.rsi_signal_mode = 0

        # History needed for pivots/RSI/volume.
        self._highs: List[float] = []
        self._lows: List[float] = []
        self._closes: List[float] = []
        self._volumes: List[float] = []
        self._timestamps: List[Any] = []

    def process_bar(
        self,
        timestamp: Any,
        open_: float,
        high: float,
        low: float,
        close: float,
        volume: float = 0.0,
        closed: bool = True,
    ) -> Dict[str, Any]:
        """
        Process one chronological candle.

        The caller should feed only closed M3 candles. If `closed=False`,
        no signal is generated, matching the requested closed-candle model.
        """
        i = len(self._closes)

        self._timestamps.append(timestamp)
        self._highs.append(float(high))
        self._lows.append(float(low))
        self._closes.append(float(close))
        self._volumes.append(float(volume))

        # Pine `barstate.isconfirmed`: the validation engine expects closed
        # candles. Do not create/confirm trade signals from a forming candle.
        if not closed:
            return self._empty_result(i, timestamp)

        cfg = self.cfg

        # ------------------------------------------------------------------
        # 1) LIQUIDITY PIVOTS
        # ------------------------------------------------------------------
        liquidity_high_raw = pine_pivot_high(
            self._highs, i, cfg.sweep_lookback, cfg.sweep_right
        )
        liquidity_low_raw = pine_pivot_low(
            self._lows, i, cfg.sweep_lookback, cfg.sweep_right
        )

        if liquidity_high_raw is not None:
            self.last_liquidity_high = liquidity_high_raw

        if liquidity_low_raw is not None:
            self.last_liquidity_low = liquidity_low_raw

        # ------------------------------------------------------------------
        # 2) UPDATE STORED LEVEL WHEN A NEW PIVOT IS CREATED
        # ------------------------------------------------------------------
        if liquidity_low_raw is not None and self.bullish_state == 0:
            self.bullish_level = liquidity_low_raw

        if liquidity_high_raw is not None and self.bearish_state == 0:
            self.bearish_level = liquidity_high_raw

        # ------------------------------------------------------------------
        # 3) VOLUME OSCILLATOR
        # ------------------------------------------------------------------
        vol_osc_all = volume_oscillator(self._volumes)
        current_volume_osc = float(vol_osc_all[-1])

        sweep_volume_confirmed = (
            current_volume_osc > cfg.sweep_volume_threshold
        )

        bullish_volume_ok = (
            (not cfg.use_volume_sweep) or sweep_volume_confirmed
        )
        bearish_volume_ok = bullish_volume_ok

        # ------------------------------------------------------------------
        # 4) RAW BULLISH / BEARISH SWEEP CONDITIONS
        # ------------------------------------------------------------------
        bullish_penetration = (
            self.last_liquidity_low is not None
            and low <= self.last_liquidity_low - cfg.break_distance
        )

        bullish_close_back = (
            (not cfg.require_close_back)
            or (
                self.last_liquidity_low is not None
                and close > self.last_liquidity_low
            )
        )

        bullish_break_ready = (
            cfg.show_sweeps
            and self.bullish_state == 0
            and bullish_penetration
            and bullish_close_back
            and bullish_volume_ok
        )

        bearish_penetration = (
            self.last_liquidity_high is not None
            and high >= self.last_liquidity_high + cfg.break_distance
        )

        bearish_close_back = (
            (not cfg.require_close_back)
            or (
                self.last_liquidity_high is not None
                and close < self.last_liquidity_high
            )
        )

        bearish_break_ready = (
            cfg.show_sweeps
            and self.bearish_state == 0
            and bearish_penetration
            and bearish_close_back
            and bearish_volume_ok
        )

        # ------------------------------------------------------------------
        # 5) CREATE BS / SS
        # ------------------------------------------------------------------
        allowed = signal_time_allowed(timestamp, cfg)

        new_bs = False
        if bullish_break_ready and allowed:
            new_bs = True
            self.bullish_state = 1
            self.bullish_level = self.last_liquidity_low
            self.bullish_bs_high = float(high)
            self.bullish_bs_bar = i

        new_ss = False
        if bearish_break_ready and allowed:
            new_ss = True
            self.bearish_state = 1
            self.bearish_level = self.last_liquidity_high
            self.bearish_ss_low = float(low)
            self.bearish_ss_bar = i

        # ------------------------------------------------------------------
        # 6) BUY CONFIRMATION
        # ------------------------------------------------------------------
        buy_signal = (
            cfg.show_buy_sell
            and self.bullish_state <= 5
            and self.bullish_bs_bar is not None
            and i == self.bullish_bs_bar + 1
            and closed
            and allowed
            and (
                (not cfg.buy_above_bs_high)
                or (
                    self.bullish_bs_high is not None
                    and close > self.bullish_bs_high
                )
            )
        )

        # ------------------------------------------------------------------
        # 7) SELL CONFIRMATION
        # ------------------------------------------------------------------
        sell_signal = (
            cfg.show_buy_sell
            and self.bearish_state <= 5
            and self.bearish_ss_bar is not None
            and i == self.bearish_ss_bar + 1
            and closed
            and allowed
            and (
                (not cfg.sell_below_ss_low)
                or (
                    self.bearish_ss_low is not None
                    and close < self.bearish_ss_low
                )
            )
        )

        # ------------------------------------------------------------------
        # 8) RSI VISIBILITY FILTER — DISPLAY ONLY
        # ------------------------------------------------------------------
        closes = np.asarray(self._closes, dtype=float)
        rsi_values = pine_rsi(closes, cfg.rsi_visibility_length)
        current_rsi = float(rsi_values[-1]) if np.isfinite(rsi_values[-1]) else np.nan

        if np.isfinite(current_rsi):
            if current_rsi >= cfg.rsi_sell_threshold:
                self.rsi_signal_mode = -1
            elif current_rsi <= cfg.rsi_buy_threshold:
                self.rsi_signal_mode = 1

        show_bs_rsi = (
            new_bs
            and (
                (not cfg.enable_rsi_visibility)
                or self.rsi_signal_mode == 1
            )
        )

        show_ss_rsi = (
            new_ss
            and (
                (not cfg.enable_rsi_visibility)
                or self.rsi_signal_mode == -1
            )
        )

        show_buy_rsi = (
            buy_signal
            and (
                (not cfg.enable_rsi_visibility)
                or self.rsi_signal_mode == 1
            )
        )

        show_sell_rsi = (
            sell_signal
            and (
                (not cfg.enable_rsi_visibility)
                or self.rsi_signal_mode == -1
            )
        )

        # ------------------------------------------------------------------
        # 9) RESET ONE-BAR SETUPS
        #
        # This happens AFTER buySignal/sellSignal calculation in Pine.
        # Therefore the BS candle itself can never be its own confirmation.
        # ------------------------------------------------------------------
        if (
            self.bullish_state == 1
            and self.bullish_bs_bar is not None
            and i >= self.bullish_bs_bar + 1
        ):
            self.bullish_state = 0
            self.bullish_bs_bar = None
            self.bullish_bs_high = None
            self.bullish_level = None

        if (
            self.bearish_state == 1
            and self.bearish_ss_bar is not None
            and i >= self.bearish_ss_bar + 1
        ):
            self.bearish_state = 0
            self.bearish_ss_bar = None
            self.bearish_ss_low = None
            self.bearish_level = None

        return {
            "bar_index": i,
            "timestamp": timestamp,
            "open": float(open_),
            "high": float(high),
            "low": float(low),
            "close": float(close),
            "volume": float(volume),

            "signal_time_allowed": bool(allowed),

            "liquidity_high_raw": liquidity_high_raw,
            "liquidity_low_raw": liquidity_low_raw,
            "last_liquidity_high": self.last_liquidity_high,
            "last_liquidity_low": self.last_liquidity_low,

            "break_distance": cfg.break_distance,
            "volume_osc": current_volume_osc,

            "bullish_penetration": bool(bullish_penetration),
            "bullish_close_back": bool(bullish_close_back),
            "bullish_break_ready": bool(bullish_break_ready),

            "bearish_penetration": bool(bearish_penetration),
            "bearish_close_back": bool(bearish_close_back),
            "bearish_break_ready": bool(bearish_break_ready),

            # RAW Pine signals — these are the important bot parity fields.
            "newBS": bool(new_bs),
            "newSS": bool(new_ss),
            "buySignal": bool(buy_signal),
            "sellSignal": bool(sell_signal),

            # RSI visibility/display fields.
            "rsi": current_rsi,
            "rsiSignalMode": int(self.rsi_signal_mode),
            "showBS_RSI": bool(show_bs_rsi),
            "showSS_RSI": bool(show_ss_rsi),
            "showBUY_RSI": bool(show_buy_rsi),
            "showSELL_RSI": bool(show_sell_rsi),

            # State after Pine reset block.
            "bullishState_after_reset": int(self.bullish_state),
            "bearishState_after_reset": int(self.bearish_state),
        }

    def _empty_result(self, i: int, timestamp: Any) -> Dict[str, Any]:
        return {
            "bar_index": i,
            "timestamp": timestamp,
            "newBS": False,
            "newSS": False,
            "buySignal": False,
            "sellSignal": False,
            "showBS_RSI": False,
            "showSS_RSI": False,
            "showBUY_RSI": False,
            "showSELL_RSI": False,
            "signal_time_allowed": signal_time_allowed(timestamp, self.cfg),
        }


# ============================================================================
# DATAFRAME DRIVER
# ============================================================================

REQUIRED_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume"]


def validate_columns(df: pd.DataFrame) -> None:
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(
            f"Missing required columns: {missing}. "
            f"Required: {REQUIRED_COLUMNS}"
        )


def run_reference(
    df: pd.DataFrame,
    config: Optional[PineConfig] = None,
    closed_column: Optional[str] = None,
) -> pd.DataFrame:
    """
    Run the reference engine over an OHLCV DataFrame.

    The input must be chronological.

    If `closed_column` is supplied, that boolean column is used as the
    Pine `barstate.isconfirmed` equivalent. Otherwise every row is treated
    as a closed candle.
    """
    validate_columns(df)

    work = df.copy()

    if not work["timestamp"].is_monotonic_increasing:
        work = work.sort_values("timestamp").reset_index(drop=True)

    engine = LiquiditySweepPineReference(config)
    results: List[Dict[str, Any]] = []

    for row in work.itertuples(index=False):
        row_dict = row._asdict()
        closed = True if closed_column is None else bool(row_dict[closed_column])

        result = engine.process_bar(
            timestamp=row_dict["timestamp"],
            open_=row_dict["open"],
            high=row_dict["high"],
            low=row_dict["low"],
            close=row_dict["close"],
            volume=row_dict["volume"],
            closed=closed,
        )
        results.append(result)

    result_df = pd.DataFrame(results)

    # Keep original data alongside reference outputs.
    return pd.concat(
        [
            work.reset_index(drop=True),
            result_df.drop(columns=["timestamp"], errors="ignore"),
        ],
        axis=1,
    )


# ============================================================================
# BOT VALIDATION HELPERS
# ============================================================================

def compare_signal_columns(
    reference: pd.DataFrame,
    bot: pd.DataFrame,
    columns: Sequence[str] = (
        "newBS",
        "newSS",
        "buySignal",
        "sellSignal",
    ),
) -> pd.DataFrame:
    """
    Compare Pine-reference signal columns against an existing bot output.

    Expected bot DataFrame columns should have the SAME names as the reference.
    The function returns only rows where at least one selected signal differs.

    This is intentionally strict: do not silently align different bar counts.
    """
    if len(reference) != len(bot):
        raise ValueError(
            f"Row count mismatch: reference={len(reference)}, bot={len(bot)}"
        )

    mismatches = []
    for i in range(len(reference)):
        row_diff = False
        record: Dict[str, Any] = {
            "bar_index": i,
            "timestamp": reference.iloc[i].get("timestamp", i),
        }

        for col in columns:
            ref_value = bool(reference.iloc[i][col])
            bot_value = bool(bot.iloc[i][col])

            record[f"{col}_reference"] = ref_value
            record[f"{col}_bot"] = bot_value
            record[f"{col}_match"] = ref_value == bot_value

            if ref_value != bot_value:
                row_diff = True

        if row_diff:
            mismatches.append(record)

    return pd.DataFrame(mismatches)


def signal_summary(df: pd.DataFrame) -> Dict[str, int]:
    """Count raw and RSI-visible signals."""
    cols = [
        "newBS",
        "newSS",
        "buySignal",
        "sellSignal",
        "showBS_RSI",
        "showSS_RSI",
        "showBUY_RSI",
        "showSELL_RSI",
    ]
    return {
        col: int(df[col].fillna(False).astype(bool).sum())
        for col in cols
        if col in df.columns
    }


# ============================================================================
# COMMAND-LINE EXAMPLE
# ============================================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Run the Python reference implementation of the supplied Pine signal logic."
    )
    parser.add_argument(
        "--csv",
        required=True,
        help="CSV containing timestamp,open,high,low,close,volume",
    )
    parser.add_argument(
        "--output",
        default="pine_reference_output.csv",
        help="Output CSV path",
    )
    args = parser.parse_args()

    data = pd.read_csv(args.csv)

    # The supplied Pine is intended for closed candles. The default reference
    # configuration is the source's actual default configuration.
    cfg = PineConfig()

    result = run_reference(data, cfg)
    result.to_csv(args.output, index=False)

    print("Pine reference configuration:")
    print(asdict(cfg))
    print(f"\nBreak distance = {cfg.break_distance}")
    print("\nSignal summary:")
    print(signal_summary(result))
    print(f"\nSaved: {args.output}")
