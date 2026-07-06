"""
Kattyy breakout strategy helpers.

This module keeps the Python breakout logic separate from the existing
EMA/RSI engine used by the bot runtime.
"""
from __future__ import annotations

from typing import Any

import pandas as pd


def _safe_last(series: pd.Series, default: float = float("nan")) -> float:
    if series.empty:
        return default
    value = series.iloc[-1]
    return float(value) if pd.notna(value) else default


def _build_breakout_frame(
    df: pd.DataFrame,
    lookback_period: int,
    trend_period: int,
    breakout_buffer_pct: float,
    breakout_atr_multiplier: float,
) -> pd.DataFrame:
    frame = df.copy()
    frame["EMA"] = frame["close"].ewm(span=trend_period, adjust=False).mean()
    frame["upper"] = frame["high"].rolling(lookback_period).max().shift(1)
    frame["lower"] = frame["low"].rolling(lookback_period).min().shift(1)
    frame["prev_close"] = frame["close"].shift(1)
    frame["prev_upper"] = frame["upper"].shift(1)
    frame["prev_lower"] = frame["lower"].shift(1)
    frame["prev_ema"] = frame["EMA"].shift(1)

    prev_close = frame["prev_close"]
    high_low = pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - prev_close).abs(),
            (frame["low"] - prev_close).abs(),
        ],
        axis=1,
    )
    frame["atr"] = high_low.max(axis=1).rolling(max(lookback_period, 14)).mean()
    frame["breakout_buffer"] = pd.concat(
        [
            (frame["close"].abs() * breakout_buffer_pct).rename("price_buffer"),
            (frame["atr"] * breakout_atr_multiplier).rename("atr_buffer"),
        ],
        axis=1,
    ).max(axis=1)
    frame["breakout_buffer"] = frame["breakout_buffer"].fillna(frame["close"].abs() * breakout_buffer_pct).fillna(0.0)
    frame["upper_threshold"] = frame["upper"] - frame["breakout_buffer"]
    frame["lower_threshold"] = frame["lower"] + frame["breakout_buffer"]
    frame["trend_rising"] = frame["EMA"] >= frame["prev_ema"]
    frame["trend_falling"] = frame["EMA"] <= frame["prev_ema"]
    frame["green_candle"] = frame["close"] > frame["open"]
    frame["red_candle"] = frame["close"] < frame["open"]
    frame["longSignal"] = (
        (frame["high"] >= frame["upper_threshold"])
        & (frame["close"] >= frame["upper_threshold"])
        & (frame["close"] >= prev_close)
        & frame["green_candle"]
    )
    frame["shortSignal"] = (
        (frame["low"] <= frame["lower_threshold"])
        & (frame["close"] <= frame["lower_threshold"])
        & (frame["close"] <= prev_close)
        & frame["red_candle"]
    )
    return frame


def _closed_candle_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Return candles excluding the currently forming bar when possible.

    MT5's `copy_rates_from_pos(..., 0, count)` includes the live candle at the
    end of the series. Using it directly makes breakout levels and close values
    repaint on every tick. Dropping the last row keeps the signal stable and
    lets the bot trade on a confirmed candle.
    """
    if df is None or len(df) <= 1:
        return df
    return df.iloc[:-1].copy()


def calculate_signal(df: pd.DataFrame, config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config or {}
    lookback_period = int(cfg.get("kattyy_lookback_period", 8))
    rr_ratio = float(cfg.get("kattyy_rr_ratio", 1.0))
    use_trend_filter = bool(cfg.get("kattyy_use_trend_filter", False))
    trend_period = int(cfg.get("kattyy_trend_period", 200))
    breakout_buffer_pct = float(cfg.get("kattyy_breakout_buffer_pct", 0.0)) / 100.0
    breakout_atr_multiplier = float(cfg.get("kattyy_breakout_atr_multiplier", 0.0))
    aggressive_mode = bool(cfg.get("kattyy_aggressive_mode", True))

    if df is None or df.empty:
        return {
            "strategy": "kattyy",
            "strategy_label": "Kattyy Breakout",
            "ema": {"signal": "neutral", "value": None, "period": trend_period},
            "rsi": {"signal": "breakout", "value": lookback_period},
            "combined": "neutral",
            "reason": "waiting for candles",
            "last_close": None,
            "upper": None,
            "lower": None,
            "lookback_period": lookback_period,
            "rr_ratio": rr_ratio,
            "trend_period": trend_period,
            "use_trend_filter": use_trend_filter,
            "breakout_buffer_pct": breakout_buffer_pct,
            "breakout_atr_multiplier": breakout_atr_multiplier,
            "aggressive_mode": aggressive_mode,
            "signal_candle_time": None,
        }

    signal_df = _closed_candle_frame(df)
    if signal_df is None or signal_df.empty:
        return {
            "strategy": "kattyy",
            "strategy_label": "Kattyy Breakout",
            "ema": {"signal": "neutral", "value": None, "period": trend_period},
            "rsi": {"signal": "breakout", "value": lookback_period},
            "combined": "neutral",
            "reason": "waiting for closed candles",
            "last_close": None,
            "upper": None,
            "lower": None,
            "lookback_period": lookback_period,
            "rr_ratio": rr_ratio,
            "trend_period": trend_period,
            "use_trend_filter": use_trend_filter,
            "breakout_buffer_pct": breakout_buffer_pct,
            "breakout_atr_multiplier": breakout_atr_multiplier,
            "aggressive_mode": aggressive_mode,
            "signal_candle_time": None,
        }

    closes = signal_df["close"].astype(float)
    frame = _build_breakout_frame(signal_df, lookback_period, trend_period, breakout_buffer_pct, breakout_atr_multiplier)

    long_signal = frame["longSignal"]
    short_signal = frame["shortSignal"]

    if use_trend_filter:
        long_signal = long_signal & ((frame["close"] >= frame["EMA"]) | frame["trend_rising"])
        short_signal = short_signal & ((frame["close"] <= frame["EMA"]) | frame["trend_falling"])

    if aggressive_mode:
        momentum_long = (frame["close"] > frame["EMA"]) & (frame["close"] > frame["prev_close"]) & frame["green_candle"]
        momentum_short = (frame["close"] < frame["EMA"]) & (frame["close"] < frame["prev_close"]) & frame["red_candle"]
        if use_trend_filter:
            momentum_long = momentum_long & frame["trend_rising"]
            momentum_short = momentum_short & frame["trend_falling"]
        long_signal = long_signal | momentum_long
        short_signal = short_signal | momentum_short

    last_close = _safe_last(closes)
    last_ema = _safe_last(frame["EMA"])
    last_upper = _safe_last(frame["upper"])
    last_lower = _safe_last(frame["lower"])
    last_upper_threshold = _safe_last(frame["upper_threshold"])
    last_lower_threshold = _safe_last(frame["lower_threshold"])
    last_high = _safe_last(frame["high"])
    last_low = _safe_last(frame["low"])
    last_open = _safe_last(frame["open"])
    last_prev_close = _safe_last(frame["prev_close"])
    trend_rising_now = bool(frame["trend_rising"].iloc[-1]) if len(frame) and pd.notna(frame["trend_rising"].iloc[-1]) else False
    trend_falling_now = bool(frame["trend_falling"].iloc[-1]) if len(frame) and pd.notna(frame["trend_falling"].iloc[-1]) else False
    last_buffer = _safe_last(frame["breakout_buffer"], 0.0)
    signal_candle_time = signal_df["time"].iloc[-1].isoformat() if "time" in signal_df.columns and len(signal_df) else None
    long_now = bool(long_signal.iloc[-1]) if len(long_signal) else False
    short_now = bool(short_signal.iloc[-1]) if len(short_signal) else False
    green_candle_now = bool(frame["green_candle"].iloc[-1]) if len(frame) else False
    red_candle_now = bool(frame["red_candle"].iloc[-1]) if len(frame) else False
    trend_state = "bullish" if last_close > last_ema else "bearish" if last_close < last_ema else "neutral"

    buy_checks = [
        {"label": "Closed candle color", "value": "green" if green_candle_now else "not green", "ok": green_candle_now},
        {"label": "High touched upper threshold", "value": f"{last_high:.2f} >= {last_upper_threshold:.2f}", "ok": bool(last_high >= last_upper_threshold) if pd.notna(last_upper_threshold) else False},
        {"label": "Close above upper threshold", "value": f"{last_close:.2f} >= {last_upper_threshold:.2f}", "ok": bool(last_close >= last_upper_threshold) if pd.notna(last_upper_threshold) else False},
        {"label": "Close rising vs previous close", "value": f"{last_close:.2f} >= {last_prev_close:.2f}", "ok": bool(last_close >= last_prev_close) if pd.notna(last_prev_close) else False},
        {"label": "Trend filter", "value": "disabled" if not use_trend_filter else ("pass" if (last_close >= last_ema or trend_rising_now) else "blocked"), "ok": True if not use_trend_filter else bool(last_close >= last_ema or trend_rising_now)},
        {"label": "Aggressive momentum", "value": "enabled" if aggressive_mode else "disabled", "ok": bool(aggressive_mode and last_close > last_ema and last_close > last_prev_close and green_candle_now) if pd.notna(last_prev_close) else False},
    ]
    sell_checks = [
        {"label": "Closed candle color", "value": "red" if red_candle_now else "not red", "ok": red_candle_now},
        {"label": "Low touched lower threshold", "value": f"{last_low:.2f} <= {last_lower_threshold:.2f}", "ok": bool(last_low <= last_lower_threshold) if pd.notna(last_lower_threshold) else False},
        {"label": "Close below lower threshold", "value": f"{last_close:.2f} <= {last_lower_threshold:.2f}", "ok": bool(last_close <= last_lower_threshold) if pd.notna(last_lower_threshold) else False},
        {"label": "Close falling vs previous close", "value": f"{last_close:.2f} <= {last_prev_close:.2f}", "ok": bool(last_close <= last_prev_close) if pd.notna(last_prev_close) else False},
        {"label": "Trend filter", "value": "disabled" if not use_trend_filter else ("pass" if (last_close <= last_ema or trend_falling_now) else "blocked"), "ok": True if not use_trend_filter else bool(last_close <= last_ema or trend_falling_now)},
        {"label": "Aggressive momentum", "value": "enabled" if aggressive_mode else "disabled", "ok": bool(aggressive_mode and last_close < last_ema and last_close < last_prev_close and red_candle_now) if pd.notna(last_prev_close) else False},
    ]

    if long_now:
        combined = "buy"
        reason = f"Breakout above upper {last_upper:.2f} with buffer {last_buffer:.2f}"
    elif short_now:
        combined = "sell"
        reason = f"Breakdown below lower {last_lower:.2f} with buffer {last_buffer:.2f}"
    else:
        combined = "neutral"
        reason = f"Awaiting breakout; close {last_close:.2f}, buffer {last_buffer:.2f}"

    return {
        "strategy": "kattyy",
        "strategy_label": "Kattyy Breakout",
        "ema": {"signal": trend_state, "value": round(last_ema, 2), "period": trend_period},
        "rsi": {"signal": "breakout", "value": lookback_period},
        "combined": combined,
        "reason": reason,
        "last_close": round(last_close, 2),
        "last_open": round(last_open, 2) if pd.notna(last_open) else None,
        "signal_candle_color": "green" if last_close > last_open else "red" if last_close < last_open else "neutral",
        "upper": round(last_upper, 2) if pd.notna(last_upper) else None,
        "lower": round(last_lower, 2) if pd.notna(last_lower) else None,
        "upper_threshold": round(last_upper_threshold, 2) if pd.notna(last_upper_threshold) else None,
        "lower_threshold": round(last_lower_threshold, 2) if pd.notna(last_lower_threshold) else None,
        "last_high": round(last_high, 2) if pd.notna(last_high) else None,
        "last_low": round(last_low, 2) if pd.notna(last_low) else None,
        "prev_close": round(last_prev_close, 2) if pd.notna(last_prev_close) else None,
        "lookback_period": lookback_period,
        "rr_ratio": rr_ratio,
        "trend_period": trend_period,
        "use_trend_filter": use_trend_filter,
        "breakout_buffer_pct": breakout_buffer_pct,
        "breakout_atr_multiplier": breakout_atr_multiplier,
        "aggressive_mode": aggressive_mode,
        "signal_candle_time": signal_candle_time,
        "long_signal": long_now,
        "short_signal": short_now,
        "kattyy_checks": {
            "state": [
                {"label": "Trend state", "value": trend_state, "ok": trend_state == "bullish" if long_now else trend_state == "bearish" if short_now else trend_state != "neutral"},
                {"label": "Entry reset", "value": str(cfg.get("kattyy_entry_mode", "none") or "none"), "ok": True},
                {"label": "Lookback / RR", "value": f"{lookback_period} / {rr_ratio}", "ok": True},
                {"label": "Buffer / ATR multiplier", "value": f"{breakout_buffer_pct * 100:.2f}% / {breakout_atr_multiplier}", "ok": True},
            ],
            "buy": buy_checks,
            "sell": sell_checks,
        },
    }


def backtest(
    df: pd.DataFrame,
    lookback_period: int = 8,
    rr_ratio: float = 1.0,
    use_trend_filter: bool = False,
    trend_period: int = 200,
    breakout_buffer_pct: float = 0.0,
    breakout_atr_multiplier: float = 0.0,
    aggressive_mode: bool = True,
    initial_capital: float = 1000.0,
) -> dict[str, Any]:
    if df is None or df.empty:
        return {"capital": initial_capital, "trades": [], "summary": {"total_trades": 0}}

    breakout_buffer_pct = float(max(0.0, breakout_buffer_pct))
    frame = _build_breakout_frame(df, lookback_period, trend_period, breakout_buffer_pct, breakout_atr_multiplier)

    if use_trend_filter:
        frame["longSignal"] = frame["longSignal"] & ((frame["close"] >= frame["EMA"]) | frame["trend_rising"])
        frame["shortSignal"] = frame["shortSignal"] & ((frame["close"] <= frame["EMA"]) | frame["trend_falling"])

    if aggressive_mode:
        momentum_long = (frame["close"] > frame["EMA"]) & (frame["close"] > frame["prev_close"]) & frame["green_candle"]
        momentum_short = (frame["close"] < frame["EMA"]) & (frame["close"] < frame["prev_close"]) & frame["red_candle"]
        if use_trend_filter:
            momentum_long = momentum_long & frame["trend_rising"]
            momentum_short = momentum_short & frame["trend_falling"]
        frame["longSignal"] = frame["longSignal"] | momentum_long
        frame["shortSignal"] = frame["shortSignal"] | momentum_short

    capital = float(initial_capital)
    position: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []

    for i in range(1, len(frame)):
        row = frame.iloc[i]
        if position is None:
            if bool(row["longSignal"]):
                entry = float(row["close"])
                stop_loss = float(frame.iloc[i - 1]["low"])
                risk = entry - stop_loss
                if risk > 0:
                    take_profit = entry + (risk * rr_ratio)
                    position = {"type": "LONG", "entry": entry, "sl": stop_loss, "tp": take_profit}
            elif bool(row["shortSignal"]):
                entry = float(row["close"])
                stop_loss = float(frame.iloc[i - 1]["high"])
                risk = stop_loss - entry
                if risk > 0:
                    take_profit = entry - (risk * rr_ratio)
                    position = {"type": "SHORT", "entry": entry, "sl": stop_loss, "tp": take_profit}
            continue

        high = float(row["high"])
        low = float(row["low"])

        if position["type"] == "LONG":
            if low <= position["sl"]:
                pnl = position["sl"] - position["entry"]
                capital += pnl
                trades.append({"Type": "LONG", "Result": "SL", "Entry": position["entry"], "Exit": position["sl"], "PnL": pnl})
                position = None
            elif high >= position["tp"]:
                pnl = position["tp"] - position["entry"]
                capital += pnl
                trades.append({"Type": "LONG", "Result": "TP", "Entry": position["entry"], "Exit": position["tp"], "PnL": pnl})
                position = None
        elif position["type"] == "SHORT":
            if high >= position["sl"]:
                pnl = position["entry"] - position["sl"]
                capital += pnl
                trades.append({"Type": "SHORT", "Result": "SL", "Entry": position["entry"], "Exit": position["sl"], "PnL": pnl})
                position = None
            elif low <= position["tp"]:
                pnl = position["entry"] - position["tp"]
                capital += pnl
                trades.append({"Type": "SHORT", "Result": "TP", "Entry": position["entry"], "Exit": position["tp"], "PnL": pnl})
                position = None

    summary = {
        "initial_capital": float(initial_capital),
        "final_capital": round(capital, 2),
        "total_trades": len(trades),
        "wins": sum(1 for trade in trades if trade["Result"] == "TP"),
        "losses": sum(1 for trade in trades if trade["Result"] == "SL"),
    }
    summary["win_rate"] = round((summary["wins"] / summary["total_trades"]) * 100, 2) if summary["total_trades"] else 0.0
    summary["total_pnl"] = round(sum(float(trade["PnL"]) for trade in trades), 2)
    return {"capital": round(capital, 2), "trades": trades, "summary": summary}
