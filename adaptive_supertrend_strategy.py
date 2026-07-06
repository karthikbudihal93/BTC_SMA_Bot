"""
Adaptive SuperTrend strategy using K-Means ATR clustering.

The implementation follows the PDF workflow:
- compute Wilder ATR
- cluster recent ATR values into high / medium / low volatility regimes
- use the centroid of the active cluster as the ATR input to SuperTrend
- emit signals on SuperTrend direction changes
"""
from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _closed_candle_frame(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) <= 1:
        return df
    return df.iloc[:-1].copy()


def _safe_last(series: pd.Series, default: float = float("nan")) -> float:
    if series.empty:
        return default
    value = series.iloc[-1]
    return float(value) if pd.notna(value) else default


def _wilder_atr(df: pd.DataFrame, atr_length: int) -> pd.Series:
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    close = df["close"].astype(float)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1.0 / max(1, atr_length), adjust=False, min_periods=atr_length).mean()


def _initial_centroids(values: np.ndarray, high_pct: float, medium_pct: float, low_pct: float) -> np.ndarray:
    atr_min = float(np.nanmin(values))
    atr_max = float(np.nanmax(values))
    span = atr_max - atr_min
    if not np.isfinite(span) or span <= 0:
        return np.array([atr_max, atr_max, atr_max], dtype=float)
    return np.array(
        [
            atr_min + span * high_pct,
            atr_min + span * medium_pct,
            atr_min + span * low_pct,
        ],
        dtype=float,
    )


def _kmeans_1d(
    values: np.ndarray,
    centroids: np.ndarray,
    tolerance: float = 1e-8,
    max_iter: int = 100,
) -> np.ndarray:
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        return centroids
    centroids = np.asarray(centroids, dtype=float).copy()
    fallback = np.array(
        [
            np.nanpercentile(arr, 75),
            np.nanpercentile(arr, 50),
            np.nanpercentile(arr, 25),
        ],
        dtype=float,
    )
    for _ in range(max_iter):
        distances = np.abs(arr[:, None] - centroids[None, :])
        labels = np.argmin(distances, axis=1)
        new_centroids = centroids.copy()
        for idx in range(3):
            cluster = arr[labels == idx]
            new_centroids[idx] = float(cluster.mean()) if cluster.size else float(fallback[idx])
        if np.allclose(new_centroids, centroids, atol=tolerance, rtol=0.0):
            centroids = new_centroids
            break
        centroids = new_centroids
    return np.sort(centroids)[::-1]


def _cluster_label(cluster_index: int) -> str:
    return {0: "HighVolatility", 1: "MediumVolatility", 2: "LowVolatility"}.get(int(cluster_index), "Unknown")


def _direction_label(direction: int | float | None) -> str:
    if direction == -1:
        return "bullish"
    if direction == 1:
        return "bearish"
    return "neutral"


def calculate_signal(df: pd.DataFrame, config: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = config or {}
    atr_length = int(cfg.get("adaptive_st_atr_length", 10))
    supertrend_factor = float(cfg.get("adaptive_st_supertrend_factor", 3.0))
    training_period = int(cfg.get("adaptive_st_training_period", 100))
    high_pct = float(cfg.get("adaptive_st_high_vol_percentile", 0.75))
    medium_pct = float(cfg.get("adaptive_st_medium_vol_percentile", 0.50))
    low_pct = float(cfg.get("adaptive_st_low_vol_percentile", 0.25))

    if df is None or df.empty:
        return {
            "strategy": "adaptive_supertrend",
            "strategy_label": "Adaptive SuperTrend",
            "combined": "neutral",
            "reason": "waiting for candles",
            "last_close": None,
            "supertrend": None,
            "direction": None,
            "direction_label": "neutral",
            "cluster": None,
            "cluster_label": None,
            "assigned_atr": None,
            "high_centroid": None,
            "medium_centroid": None,
            "low_centroid": None,
            "atr_length": atr_length,
            "supertrend_factor": supertrend_factor,
            "training_period": training_period,
            "high_vol_percentile": high_pct,
            "medium_vol_percentile": medium_pct,
            "low_vol_percentile": low_pct,
            "signal_candle_time": None,
        }

    signal_df = _closed_candle_frame(df)
    if signal_df is None or signal_df.empty:
        return {
            "strategy": "adaptive_supertrend",
            "strategy_label": "Adaptive SuperTrend",
            "combined": "neutral",
            "reason": "waiting for closed candles",
            "last_close": None,
            "supertrend": None,
            "direction": None,
            "direction_label": "neutral",
            "cluster": None,
            "cluster_label": None,
            "assigned_atr": None,
            "high_centroid": None,
            "medium_centroid": None,
            "low_centroid": None,
            "atr_length": atr_length,
            "supertrend_factor": supertrend_factor,
            "training_period": training_period,
            "high_vol_percentile": high_pct,
            "medium_vol_percentile": medium_pct,
            "low_vol_percentile": low_pct,
            "signal_candle_time": None,
        }

    frame = signal_df.copy()
    frame["atr"] = _wilder_atr(frame, atr_length)

    n = len(frame)
    upper_band = np.full(n, np.nan, dtype=float)
    lower_band = np.full(n, np.nan, dtype=float)
    supertrend = np.full(n, np.nan, dtype=float)
    direction = np.full(n, np.nan, dtype=float)
    cluster = np.full(n, np.nan, dtype=float)
    assigned_atr = np.full(n, np.nan, dtype=float)
    high_centroids = np.full(n, np.nan, dtype=float)
    medium_centroids = np.full(n, np.nan, dtype=float)
    low_centroids = np.full(n, np.nan, dtype=float)

    prev_upper = np.nan
    prev_lower = np.nan
    prev_supertrend = np.nan
    prev_direction = np.nan
    prev_close = np.nan

    for i in range(n):
        atr_value = float(frame["atr"].iloc[i]) if pd.notna(frame["atr"].iloc[i]) else np.nan
        if not np.isfinite(atr_value):
            prev_close = float(frame["close"].iloc[i])
            continue

        start = max(0, i - training_period + 1)
        atr_window = frame["atr"].iloc[start : i + 1].dropna().to_numpy(dtype=float)
        if atr_window.size < 3:
            prev_close = float(frame["close"].iloc[i])
            continue

        centroids = _initial_centroids(atr_window, high_pct, medium_pct, low_pct)
        centroids = _kmeans_1d(atr_window, centroids)
        high_centroids[i], medium_centroids[i], low_centroids[i] = centroids.tolist()

        distances = np.abs(centroids - atr_value)
        cluster_idx = int(np.argmin(distances))
        cluster[i] = cluster_idx
        assigned_atr[i] = float(centroids[cluster_idx])

        hl2 = (float(frame["high"].iloc[i]) + float(frame["low"].iloc[i])) / 2.0
        upper = hl2 + supertrend_factor * assigned_atr[i]
        lower = hl2 - supertrend_factor * assigned_atr[i]

        if np.isfinite(prev_upper) and np.isfinite(prev_close) and prev_close <= prev_upper and upper >= prev_upper:
            upper = prev_upper
        if np.isfinite(prev_lower) and np.isfinite(prev_close) and prev_close >= prev_lower and lower <= prev_lower:
            lower = prev_lower

        upper_band[i] = upper
        lower_band[i] = lower

        close = float(frame["close"].iloc[i])
        if not np.isfinite(prev_direction):
            current_direction = 1.0
        elif np.isfinite(prev_supertrend) and np.isfinite(prev_upper) and np.isclose(prev_supertrend, prev_upper, rtol=0.0, atol=1e-9):
            current_direction = -1.0 if close > upper else 1.0
        else:
            current_direction = 1.0 if close < lower else -1.0

        current_supertrend = lower if current_direction == -1.0 else upper
        direction[i] = current_direction
        supertrend[i] = current_supertrend

        prev_upper = upper
        prev_lower = lower
        prev_supertrend = current_supertrend
        prev_direction = current_direction
        prev_close = close

    valid_idx = np.where(np.isfinite(direction))[0]
    if valid_idx.size == 0:
        return {
            "strategy": "adaptive_supertrend",
            "strategy_label": "Adaptive SuperTrend",
            "combined": "neutral",
            "reason": "waiting for enough ATR history",
            "last_close": round(float(frame["close"].iloc[-1]), 2),
            "supertrend": None,
            "direction": None,
            "direction_label": "neutral",
            "cluster": None,
            "cluster_label": None,
            "assigned_atr": None,
            "high_centroid": None,
            "medium_centroid": None,
            "low_centroid": None,
            "atr_length": atr_length,
            "supertrend_factor": supertrend_factor,
            "training_period": training_period,
            "high_vol_percentile": high_pct,
            "medium_vol_percentile": medium_pct,
            "low_vol_percentile": low_pct,
            "signal_candle_time": frame["time"].iloc[-1].isoformat() if "time" in frame.columns and len(frame) else None,
        }

    last_idx = int(valid_idx[-1])
    prev_idx = int(valid_idx[-2]) if valid_idx.size >= 2 else None

    last_direction = int(direction[last_idx])
    prev_direction_value = int(direction[prev_idx]) if prev_idx is not None else None
    last_cluster = int(cluster[last_idx]) if np.isfinite(cluster[last_idx]) else None
    last_supertrend = float(supertrend[last_idx]) if np.isfinite(supertrend[last_idx]) else None
    last_assigned_atr = float(assigned_atr[last_idx]) if np.isfinite(assigned_atr[last_idx]) else None
    last_high_centroid = float(high_centroids[last_idx]) if np.isfinite(high_centroids[last_idx]) else None
    last_medium_centroid = float(medium_centroids[last_idx]) if np.isfinite(medium_centroids[last_idx]) else None
    last_low_centroid = float(low_centroids[last_idx]) if np.isfinite(low_centroids[last_idx]) else None
    last_close = float(frame["close"].iloc[last_idx])
    signal_candle_time = frame["time"].iloc[last_idx].isoformat() if "time" in frame.columns else None

    if prev_direction_value is not None and last_direction != prev_direction_value:
        combined = "buy" if last_direction == -1 else "sell"
    else:
        combined = "neutral"

    if combined == "buy":
        reason = (
            f"Bullish SuperTrend flip; cluster {_cluster_label(last_cluster or 0)}, "
            f"ATR {last_assigned_atr:.2f}"
        )
    elif combined == "sell":
        reason = (
            f"Bearish SuperTrend flip; cluster {_cluster_label(last_cluster or 0)}, "
            f"ATR {last_assigned_atr:.2f}"
        )
    else:
        reason = (
            f"Trend { _direction_label(last_direction) }; cluster {_cluster_label(last_cluster or 0)}, "
            f"ATR {last_assigned_atr:.2f}"
        ) if last_assigned_atr is not None else f"Trend {_direction_label(last_direction)}"

    return {
        "strategy": "adaptive_supertrend",
        "strategy_label": "Adaptive SuperTrend",
        "combined": combined,
        "reason": reason,
        "last_close": round(last_close, 2),
        "supertrend": round(last_supertrend, 2) if last_supertrend is not None else None,
        "direction": last_direction,
        "direction_label": _direction_label(last_direction),
        "cluster": last_cluster,
        "cluster_label": _cluster_label(last_cluster) if last_cluster is not None else None,
        "assigned_atr": round(last_assigned_atr, 2) if last_assigned_atr is not None else None,
        "high_centroid": round(last_high_centroid, 2) if last_high_centroid is not None else None,
        "medium_centroid": round(last_medium_centroid, 2) if last_medium_centroid is not None else None,
        "low_centroid": round(last_low_centroid, 2) if last_low_centroid is not None else None,
        "atr_length": atr_length,
        "supertrend_factor": supertrend_factor,
        "training_period": training_period,
        "high_vol_percentile": high_pct,
        "medium_vol_percentile": medium_pct,
        "low_vol_percentile": low_pct,
        "signal_candle_time": signal_candle_time,
        "long_signal": combined == "buy",
        "short_signal": combined == "sell",
    }


def backtest(
    df: pd.DataFrame,
    atr_length: int = 10,
    supertrend_factor: float = 3.0,
    training_period: int = 100,
    high_vol_percentile: float = 0.75,
    medium_vol_percentile: float = 0.50,
    low_vol_percentile: float = 0.25,
    initial_capital: float = 1000.0,
) -> dict[str, Any]:
    if df is None or df.empty:
        return {"capital": initial_capital, "trades": [], "summary": {"total_trades": 0}}

    frame = df.copy()
    if "time" not in frame.columns:
        frame["time"] = pd.NaT
    frame["atr"] = _wilder_atr(frame, atr_length)

    capital = float(initial_capital)
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    prev_direction: int | None = None
    prev_upper = np.nan
    prev_lower = np.nan
    prev_supertrend = np.nan
    prev_close = np.nan

    for i in range(len(frame)):
        atr_value = float(frame["atr"].iloc[i]) if pd.notna(frame["atr"].iloc[i]) else np.nan
        if not np.isfinite(atr_value):
            prev_close = float(frame["close"].iloc[i])
            continue
        start = max(0, i - training_period + 1)
        atr_window = frame["atr"].iloc[start : i + 1].dropna().to_numpy(dtype=float)
        if atr_window.size < 3:
            prev_close = float(frame["close"].iloc[i])
            continue

        centroids = _kmeans_1d(
            atr_window,
            _initial_centroids(atr_window, high_vol_percentile, medium_vol_percentile, low_vol_percentile),
        )
        assigned_atr_i = float(centroids[int(np.argmin(np.abs(centroids - atr_value)))])
        hl2 = (float(frame["high"].iloc[i]) + float(frame["low"].iloc[i])) / 2.0
        upper = hl2 + supertrend_factor * assigned_atr_i
        lower = hl2 - supertrend_factor * assigned_atr_i

        if np.isfinite(prev_upper) and np.isfinite(prev_close) and prev_close <= prev_upper and upper >= prev_upper:
            upper = prev_upper
        if np.isfinite(prev_lower) and np.isfinite(prev_close) and prev_close >= prev_lower and lower <= prev_lower:
            lower = prev_lower

        close = float(frame["close"].iloc[i])
        if prev_direction is None:
            current_direction = 1
        elif np.isfinite(prev_supertrend) and np.isfinite(prev_upper) and np.isclose(prev_supertrend, prev_upper, rtol=0.0, atol=1e-9):
            current_direction = -1 if close > upper else 1
        else:
            current_direction = 1 if close < lower else -1

        current_supertrend = lower if current_direction == -1 else upper
        prev_upper = upper
        prev_lower = lower
        prev_supertrend = current_supertrend

        if position is None:
            position = {"direction": current_direction, "entry": close}
        elif current_direction != prev_direction:
            exit_time = frame["time"].iloc[i].isoformat() if "time" in frame.columns else None
            if position["direction"] == -1:
                pnl = close - position["entry"]
                capital += pnl
                trades.append(
                    {
                        "type": "LONG",
                        "entry": position["entry"],
                        "exit": close,
                        "pnl": round(pnl, 2),
                        "time": exit_time,
                    }
                )
            else:
                pnl = position["entry"] - close
                capital += pnl
                trades.append(
                    {
                        "type": "SHORT",
                        "entry": position["entry"],
                        "exit": close,
                        "pnl": round(pnl, 2),
                        "time": exit_time,
                    }
                )
            position = {"direction": current_direction, "entry": close}

        prev_direction = current_direction
        prev_close = close

    wins = sum(1 for t in trades if float(t["pnl"]) > 0)
    losses = sum(1 for t in trades if float(t["pnl"]) <= 0)
    return {
        "capital": round(capital, 2),
        "trades": trades,
        "summary": {
            "total_trades": len(trades),
            "wins": wins,
            "losses": losses,
            "win_rate": round((wins / len(trades) * 100.0) if trades else 0.0, 2),
        },
    }
