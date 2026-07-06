"""
Codex BTC scalper strategy.

This strategy is intentionally separate from Kattyy. It looks for short-term
trend continuation with enough volume/volatility to justify a tight stop and a
higher reward target.
"""
from __future__ import annotations

import math
from typing import Any

import pandas as pd


def _cfg_float(cfg: dict[str, Any], key: str, default: float) -> float:
    try:
        return float(cfg.get(key, default) or default)
    except (TypeError, ValueError):
        return default


def _cfg_int(cfg: dict[str, Any], key: str, default: int) -> int:
    try:
        return int(cfg.get(key, default) or default)
    except (TypeError, ValueError):
        return default


def _closed(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) <= 1:
        return df
    return df.iloc[:-1].copy()


def _session_allowed(time_value: Any, cfg: dict[str, Any]) -> tuple[bool, str]:
    if not bool(cfg.get("codex_session_filter_enabled", True)):
        return True, "session filter disabled"
    try:
        start = int(cfg.get("codex_session_utc_start", 13) or 13) % 24
        end = int(cfg.get("codex_session_utc_end", 21) or 21) % 24
    except (TypeError, ValueError):
        start, end = 13, 21
    timestamp = pd.Timestamp(time_value)
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("Asia/Kolkata")
    hour = int(timestamp.tz_convert("UTC").hour)
    allowed = start <= hour < end if start < end else hour >= start or hour < end
    return allowed, f"UTC {hour:02d}:00, allowed {start:02d}:00-{end:02d}:00"


def build_frame(df: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    frame = df.copy()
    fast = _cfg_int(cfg, "codex_fast_ema", 6)
    slow = _cfg_int(cfg, "codex_slow_ema", 21)
    trend = _cfg_int(cfg, "codex_trend_ema", 50)
    atr_period = _cfg_int(cfg, "codex_atr_period", 14)
    breakout = _cfg_int(cfg, "codex_breakout_lookback", 10)
    volume_window = _cfg_int(cfg, "codex_volume_window", 20)

    close = frame["close"].astype(float)
    high = frame["high"].astype(float)
    low = frame["low"].astype(float)
    open_ = frame["open"].astype(float)
    prev_close = close.shift(1)

    frame["fast_ema"] = close.ewm(span=fast, adjust=False).mean()
    frame["slow_ema"] = close.ewm(span=slow, adjust=False).mean()
    frame["trend_ema"] = close.ewm(span=trend, adjust=False).mean()
    frame["prev_fast_ema"] = frame["fast_ema"].shift(1)
    frame["prev_slow_ema"] = frame["slow_ema"].shift(1)
    frame["range"] = high - low
    frame["body"] = (close - open_).abs()
    true_range = pd.concat([(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    frame["atr"] = true_range.rolling(atr_period).mean()
    frame["upper"] = high.rolling(breakout).max().shift(1)
    frame["lower"] = low.rolling(breakout).min().shift(1)

    volume_col = "volume" if "volume" in frame.columns else "tick_volume" if "tick_volume" in frame.columns else None
    if volume_col:
        volume = pd.to_numeric(frame[volume_col], errors="coerce").fillna(0.0)
    else:
        volume = pd.Series(0.0, index=frame.index)
    frame["volume_value"] = volume
    frame["volume_avg"] = volume.shift(1).rolling(volume_window).mean()
    frame["volume_ratio"] = volume / frame["volume_avg"].replace(0, pd.NA)
    frame["volume_ratio"] = frame["volume_ratio"].replace([math.inf, -math.inf], pd.NA).fillna(0.0)

    return frame


def signal_series(frame: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    out = build_frame(frame, cfg)
    volume_min = _cfg_float(cfg, "codex_volume_multiplier", 1.5)
    atr_min = _cfg_float(cfg, "codex_min_atr_points", 20.0)
    atr_max = _cfg_float(cfg, "codex_max_atr_points", 500.0)
    body_min = _cfg_float(cfg, "codex_min_body_atr", 0.05)
    point = _cfg_float(cfg, "codex_point_size", 1.0)
    if point <= 0:
        point = 0.01

    atr_points = out["atr"] / point
    volume_ok = out["volume_ratio"] >= volume_min
    atr_ok = (atr_points >= atr_min) & (atr_points <= atr_max)
    body_ok = out["body"] >= (out["atr"] * body_min)
    bullish_trend = (out["close"] > out["trend_ema"]) & (out["fast_ema"] > out["slow_ema"])
    bearish_trend = (out["close"] < out["trend_ema"]) & (out["fast_ema"] < out["slow_ema"])
    fast_cross_up = (out["fast_ema"] > out["slow_ema"]) & (out["prev_fast_ema"] <= out["prev_slow_ema"])
    fast_cross_down = (out["fast_ema"] < out["slow_ema"]) & (out["prev_fast_ema"] >= out["prev_slow_ema"])
    long_break = (out["close"] > out["upper"]) | fast_cross_up
    short_break = (out["close"] < out["lower"]) | fast_cross_down

    out["longSignal"] = bullish_trend & long_break & volume_ok & atr_ok & body_ok & (out["close"] > out["open"])
    out["shortSignal"] = bearish_trend & short_break & volume_ok & atr_ok & body_ok & (out["close"] < out["open"])
    out["atr_points"] = atr_points
    out["volume_ok"] = volume_ok
    out["atr_ok"] = atr_ok
    out["body_ok"] = body_ok
    out["bullish_trend"] = bullish_trend
    out["bearish_trend"] = bearish_trend
    return out


def calculate_signal(df: pd.DataFrame, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = cfg or {}
    signal_df = _closed(df)
    if signal_df is None or signal_df.empty:
        return {
            "strategy": "codex",
            "strategy_label": "Codex Scalper",
            "combined": "neutral",
            "reason": "waiting for closed candles",
            "ema": {"signal": "neutral"},
            "rsi": {"signal": "scalper", "value": None},
        }

    frame = signal_series(signal_df, cfg)
    row = frame.iloc[-1]
    long_now = bool(row.get("longSignal", False))
    short_now = bool(row.get("shortSignal", False))
    session_ok, session_reason = _session_allowed(row.get("time"), cfg) if "time" in frame.columns else (True, "session unavailable")
    if not session_ok:
        long_now = False
        short_now = False
    trend_state = "bullish" if bool(row.get("bullish_trend", False)) else "bearish" if bool(row.get("bearish_trend", False)) else "neutral"
    combined = "buy" if long_now else "sell" if short_now else "neutral"
    atr_points = float(row["atr_points"]) if pd.notna(row.get("atr_points")) else None
    volume_ratio = float(row["volume_ratio"]) if pd.notna(row.get("volume_ratio")) else None
    reason = (
        "Codex long continuation: trend, breakout, ATR and volume aligned"
        if long_now
        else "Codex short continuation: trend, breakdown, ATR and volume aligned"
        if short_now
        else f"Codex session blocked: {session_reason}"
        if not session_ok
        else "Waiting for Codex trend + breakout + volume alignment"
    )
    checks = {
        "state": [
            {"label": "Trend", "value": trend_state, "ok": trend_state != "neutral"},
            {"label": "ATR points", "value": f"{atr_points:.2f}" if atr_points is not None else "waiting", "ok": bool(row.get("atr_ok", False))},
            {"label": "Volume ratio", "value": f"{volume_ratio:.2f}x" if volume_ratio is not None else "waiting", "ok": bool(row.get("volume_ok", False))},
            {"label": "Body expansion", "value": "pass" if bool(row.get("body_ok", False)) else "waiting", "ok": bool(row.get("body_ok", False))},
            {"label": "Session", "value": session_reason, "ok": session_ok},
        ],
        "buy": [
            {"label": "Close above trend EMA", "value": f"{float(row['close']):.2f} > {float(row['trend_ema']):.2f}", "ok": bool(row.get("bullish_trend", False))},
            {"label": "Breakout/cross", "value": f"close {float(row['close']):.2f} / upper {float(row['upper']):.2f}" if pd.notna(row.get("upper")) else "waiting", "ok": long_now},
        ],
        "sell": [
            {"label": "Close below trend EMA", "value": f"{float(row['close']):.2f} < {float(row['trend_ema']):.2f}", "ok": bool(row.get("bearish_trend", False))},
            {"label": "Breakdown/cross", "value": f"close {float(row['close']):.2f} / lower {float(row['lower']):.2f}" if pd.notna(row.get("lower")) else "waiting", "ok": short_now},
        ],
    }
    return {
        "strategy": "codex",
        "strategy_label": "Codex Scalper",
        "combined": combined,
        "reason": reason,
        "ema": {"signal": trend_state, "fast": round(float(row["fast_ema"]), 2), "slow": round(float(row["slow_ema"]), 2)},
        "rsi": {"signal": "volume", "value": round(volume_ratio, 2) if volume_ratio is not None else None},
        "last_close": round(float(row["close"]), 2),
        "atr_points": round(atr_points, 2) if atr_points is not None else None,
        "volume_ratio": round(volume_ratio, 2) if volume_ratio is not None else None,
        "codex_checks": checks,
    }
