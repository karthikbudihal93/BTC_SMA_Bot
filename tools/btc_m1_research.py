from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "candles" / "BTCUSD_M1.csv"
OUT_DIR = ROOT / "data" / "backtests" / "btc_m1_research"


@dataclass(frozen=True)
class StrategySpec:
    name: str
    params: dict


@dataclass(frozen=True)
class CostSpec:
    fee_bps_per_side: float = 4.0
    slippage_ticks: int = 1
    tick_size: float = 0.01

    @property
    def fee_fraction_round_trip(self) -> float:
        return 2.0 * self.fee_bps_per_side / 10_000.0

    @property
    def slippage_points(self) -> float:
        return self.slippage_ticks * self.tick_size


@dataclass(frozen=True)
class BacktestConfig:
    initial_equity: float = 10_000.0
    risk_fraction: float = 0.005
    compound: bool = True
    max_holding_bars: int = 240
    conservative_same_bar: bool = True
    delayed_entry_bars: int = 0
    early_exit_bars: int = 0


def load_candles(path: Path = DATA_PATH) -> pd.DataFrame:
    frame = pd.read_csv(path)
    iso_rows = frame["date"].astype(str).str.contains("T", regex=False)
    if iso_rows.any():
        shifted = frame.loc[iso_rows, ["time", "open", "high", "low", "close"]].copy()
        frame.loc[iso_rows, "volume"] = shifted["close"]
        frame.loc[iso_rows, "close"] = shifted["low"]
        frame.loc[iso_rows, "low"] = shifted["high"]
        frame.loc[iso_rows, "high"] = shifted["open"]
        frame.loc[iso_rows, "open"] = pd.to_numeric(shifted["time"], errors="coerce")
        frame.loc[iso_rows, "time"] = frame.loc[iso_rows, "date"]

    regular_rows = ~iso_rows
    frame.loc[regular_rows, "time"] = (
        frame.loc[regular_rows, "date"].astype(str) + " " + frame.loc[regular_rows, "time"].astype(str)
    )
    frame["time"] = pd.to_datetime(frame["time"], format="mixed", errors="coerce")
    for col in ("open", "high", "low", "close", "volume"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame["volume"] = frame["volume"].fillna(0.0)
    frame = frame.dropna(subset=["time", "open", "high", "low", "close"])
    frame = frame.sort_values("time").drop_duplicates("time").reset_index(drop=True)
    valid = (frame["high"] >= frame[["open", "close", "low"]].max(axis=1)) & (
        frame["low"] <= frame[["open", "close", "high"]].min(axis=1)
    )
    return frame.loc[valid].reset_index(drop=True)


def add_features(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close = out["close"]
    high = out["high"]
    low = out["low"]
    volume = out["volume"]
    prev_close = close.shift(1)
    tr = pd.concat([(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1).max(axis=1)
    out["ret_1"] = close.pct_change()
    out["atr_14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    out["atr_60"] = tr.ewm(alpha=1 / 60, adjust=False).mean()
    out["ema_20"] = close.ewm(span=20, adjust=False).mean()
    out["ema_50"] = close.ewm(span=50, adjust=False).mean()
    out["ema_200"] = close.ewm(span=200, adjust=False).mean()
    out["sma_50"] = close.rolling(50).mean()
    out["donchian_high_20"] = high.shift(1).rolling(20).max()
    out["donchian_low_20"] = low.shift(1).rolling(20).min()
    out["donchian_high_55"] = high.shift(1).rolling(55).max()
    out["donchian_low_55"] = low.shift(1).rolling(55).min()
    out["range_pct"] = (high - low) / close
    out["range_rank_120"] = out["range_pct"].rolling(120).rank(pct=True)
    out["atr_rank_240"] = out["atr_14"].rolling(240).rank(pct=True)
    out["vol_sma_60"] = volume.rolling(60).mean()
    out["rel_volume"] = volume / out["vol_sma_60"].replace(0, np.nan)
    out["rel_volume"] = out["rel_volume"].replace([np.inf, -np.inf], np.nan).fillna(1.0)
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    out["rsi_14"] = 100 - (100 / (1 + rs))
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    out["macd"] = ema12 - ema26
    out["macd_signal"] = out["macd"].ewm(span=9, adjust=False).mean()
    mid = close.rolling(20).mean()
    sd = close.rolling(20).std()
    out["bb_mid"] = mid
    out["bb_upper"] = mid + 2 * sd
    out["bb_lower"] = mid - 2 * sd
    out["bb_width"] = (out["bb_upper"] - out["bb_lower"]) / close
    out["bb_width_rank_240"] = out["bb_width"].rolling(240).rank(pct=True)
    typical = (high + low + close) / 3
    session = out["time"].dt.date
    out["vwap"] = (typical * volume.replace(0, np.nan)).groupby(session).cumsum() / volume.replace(0, np.nan).groupby(session).cumsum()
    out["vwap"] = out["vwap"].fillna(out["ema_50"])

    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    plus_di = 100 * pd.Series(plus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / out["atr_14"]
    minus_di = 100 * pd.Series(minus_dm, index=out.index).ewm(alpha=1 / 14, adjust=False).mean() / out["atr_14"]
    out["adx_14"] = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)).ewm(
        alpha=1 / 14, adjust=False
    ).mean()
    return out


def signals_breakout_pullback(df: pd.DataFrame, params: dict) -> pd.Series:
    atr_mult = params.get("atr_mult", 0.10)
    adx_min = params.get("adx_min", 18)
    trend_up = (df["ema_50"] > df["ema_200"]) & (df["close"] > df["vwap"])
    trend_down = (df["ema_50"] < df["ema_200"]) & (df["close"] < df["vwap"])
    compressed = df["bb_width_rank_240"] < params.get("compression_rank", 0.45)
    expanding = df["range_rank_120"] > params.get("expansion_rank", 0.55)
    long_sig = trend_up & (df["close"] > df["donchian_high_20"] + atr_mult * df["atr_14"]) & expanding & (df["adx_14"] > adx_min)
    short_sig = trend_down & (df["close"] < df["donchian_low_20"] - atr_mult * df["atr_14"]) & expanding & (df["adx_14"] > adx_min)
    sig = pd.Series(0, index=df.index, dtype=int)
    sig.loc[long_sig & (compressed.shift(1).rolling(10).max().fillna(0).astype(bool))] = 1
    sig.loc[short_sig & (compressed.shift(1).rolling(10).max().fillna(0).astype(bool))] = -1
    return sig


def signals_sweep_reversal(df: pd.DataFrame, params: dict) -> pd.Series:
    lookback = params.get("lookback", 20)
    sweep_buffer = params.get("sweep_atr", 0.03)
    lo = df["low"].shift(1).rolling(lookback).min()
    hi = df["high"].shift(1).rolling(lookback).max()
    long_sig = (
        (df["low"] < lo - sweep_buffer * df["atr_14"])
        & (df["close"] > lo)
        & (df["rsi_14"] < params.get("rsi_long_max", 42))
        & (df["atr_rank_240"] < params.get("atr_rank_max", 0.85))
    )
    short_sig = (
        (df["high"] > hi + sweep_buffer * df["atr_14"])
        & (df["close"] < hi)
        & (df["rsi_14"] > params.get("rsi_short_min", 58))
        & (df["atr_rank_240"] < params.get("atr_rank_max", 0.85))
    )
    sig = pd.Series(0, index=df.index, dtype=int)
    sig.loc[long_sig] = 1
    sig.loc[short_sig] = -1
    return sig


def signals_vwap_mean_reversion(df: pd.DataFrame, params: dict) -> pd.Series:
    dev = params.get("atr_dev", 1.2) * df["atr_14"]
    calm = (df["adx_14"] < params.get("adx_max", 22)) & (df["atr_rank_240"] < params.get("atr_rank_max", 0.65))
    long_sig = calm & (df["low"] < df["bb_lower"]) & (df["close"] > df["bb_lower"]) & (df["close"] < df["vwap"] - dev)
    short_sig = calm & (df["high"] > df["bb_upper"]) & (df["close"] < df["bb_upper"]) & (df["close"] > df["vwap"] + dev)
    sig = pd.Series(0, index=df.index, dtype=int)
    sig.loc[long_sig] = 1
    sig.loc[short_sig] = -1
    return sig


def signals_trend_pullback(df: pd.DataFrame, params: dict) -> pd.Series:
    pullback_atr = params.get("pullback_atr", 0.35)
    trend_gap = params.get("trend_gap", 0.0008)
    adx_min = params.get("adx_min", 18)
    trend_up = (df["ema_50"] > df["ema_200"] * (1 + trend_gap)) & (df["close"] > df["ema_200"])
    trend_down = (df["ema_50"] < df["ema_200"] * (1 - trend_gap)) & (df["close"] < df["ema_200"])
    pulled_long = df["low"].rolling(5).min() <= df["ema_50"] + pullback_atr * df["atr_14"]
    pulled_short = df["high"].rolling(5).max() >= df["ema_50"] - pullback_atr * df["atr_14"]
    resume_long = (df["close"] > df["ema_20"]) & (df["close"] > df["open"]) & (df["macd"] > df["macd_signal"])
    resume_short = (df["close"] < df["ema_20"]) & (df["close"] < df["open"]) & (df["macd"] < df["macd_signal"])
    vol_ok = df["atr_rank_240"].between(params.get("atr_rank_min", 0.20), params.get("atr_rank_max", 0.95))
    long_sig = trend_up & pulled_long & resume_long & (df["adx_14"] > adx_min) & vol_ok
    short_sig = trend_down & pulled_short & resume_short & (df["adx_14"] > adx_min) & vol_ok
    sig = pd.Series(0, index=df.index, dtype=int)
    sig.loc[long_sig] = 1
    sig.loc[short_sig] = -1
    return sig


SIGNAL_FACTORIES: dict[str, Callable[[pd.DataFrame, dict], pd.Series]] = {
    "breakout_pullback": signals_breakout_pullback,
    "sweep_reversal": signals_sweep_reversal,
    "vwap_mean_reversion": signals_vwap_mean_reversion,
    "trend_pullback": signals_trend_pullback,
}


def stop_target_for_trade(df: pd.DataFrame, idx: int, side: int, entry: float, params: dict) -> tuple[float, float]:
    stop_atr = params.get("stop_atr", 1.2)
    rr = params.get("rr", 1.5)
    swing_look = params.get("swing_lookback", 10)
    row = df.iloc[idx]
    if side == 1:
        swing_stop = df["low"].iloc[max(0, idx - swing_look) : idx].min()
        stop = min(entry - stop_atr * row["atr_14"], swing_stop)
        risk = max(entry - stop, row["atr_14"] * 0.25)
        stop = entry - risk
        target = entry + rr * risk
    else:
        swing_stop = df["high"].iloc[max(0, idx - swing_look) : idx].max()
        stop = max(entry + stop_atr * row["atr_14"], swing_stop)
        risk = max(stop - entry, row["atr_14"] * 0.25)
        stop = entry + risk
        target = entry - rr * risk
    return float(stop), float(target)


def backtest(
    df: pd.DataFrame,
    spec: StrategySpec,
    costs: CostSpec,
    config: BacktestConfig,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    sig = SIGNAL_FACTORIES[spec.name](df, spec.params).fillna(0).astype(int)
    trades: list[dict] = []
    equity = config.initial_equity
    equity_points = [{"time": df["time"].iloc[0], "equity": equity}]
    i = max(260, config.delayed_entry_bars)
    while i < len(df) - 2:
        side = int(sig.iloc[i])
        if side == 0:
            i += 1
            continue
        entry_i = i + 1 + config.delayed_entry_bars
        if entry_i >= len(df):
            break
        entry = float(df["open"].iloc[entry_i] + side * costs.slippage_points)
        stop, target = stop_target_for_trade(df, entry_i, side, entry, spec.params)
        risk_points = abs(entry - stop)
        if not np.isfinite(risk_points) or risk_points <= 0:
            i += 1
            continue
        risk_capital = (equity if config.compound else config.initial_equity) * config.risk_fraction
        units = risk_capital / risk_points
        exit_price = float(df["close"].iloc[entry_i])
        exit_reason = "max_hold"
        exit_i = min(entry_i + config.max_holding_bars, len(df) - 1)
        intrabar_stop = False
        max_j = min(entry_i + config.max_holding_bars - config.early_exit_bars, len(df) - 1)
        for j in range(entry_i, max_j + 1):
            bar = df.iloc[j]
            if side == 1:
                stop_hit = bar["low"] <= stop
                target_hit = bar["high"] >= target
                if stop_hit and (config.conservative_same_bar or not target_hit):
                    exit_price = stop - costs.slippage_points
                    exit_reason = "stop"
                    exit_i = j
                    intrabar_stop = True
                    break
                if target_hit:
                    exit_price = target - costs.slippage_points
                    exit_reason = "target"
                    exit_i = j
                    break
                if spec.params.get("ema_trail", False) and j > entry_i + 3 and bar["close"] < bar["ema_20"]:
                    exit_price = float(bar["close"] - costs.slippage_points)
                    exit_reason = "ema_trail"
                    exit_i = j
                    break
            else:
                stop_hit = bar["high"] >= stop
                target_hit = bar["low"] <= target
                if stop_hit and (config.conservative_same_bar or not target_hit):
                    exit_price = stop + costs.slippage_points
                    exit_reason = "stop"
                    exit_i = j
                    intrabar_stop = True
                    break
                if target_hit:
                    exit_price = target + costs.slippage_points
                    exit_reason = "target"
                    exit_i = j
                    break
                if spec.params.get("ema_trail", False) and j > entry_i + 3 and bar["close"] > bar["ema_20"]:
                    exit_price = float(bar["close"] + costs.slippage_points)
                    exit_reason = "ema_trail"
                    exit_i = j
                    break
        gross_pnl = (exit_price - entry) * side * units
        fee = (abs(entry) + abs(exit_price)) * units * (costs.fee_bps_per_side / 10_000.0)
        net_pnl = gross_pnl - fee
        r_multiple = net_pnl / risk_capital if risk_capital else 0.0
        equity += net_pnl
        trades.append(
            {
                "strategy": spec.name,
                "params": json.dumps(spec.params, sort_keys=True),
                "entry_time": df["time"].iloc[entry_i],
                "exit_time": df["time"].iloc[exit_i],
                "side": "long" if side == 1 else "short",
                "entry": entry,
                "stop": stop,
                "target": target,
                "exit": exit_price,
                "exit_reason": exit_reason,
                "intrabar_stop": intrabar_stop,
                "risk_points": risk_points,
                "units": units,
                "gross_pnl": gross_pnl,
                "fees": fee,
                "net_pnl": net_pnl,
                "r_multiple": r_multiple,
                "equity": equity,
                "holding_minutes": int(exit_i - entry_i + 1),
            }
        )
        equity_points.append({"time": df["time"].iloc[exit_i], "equity": equity})
        i = exit_i + 1
    return pd.DataFrame(trades), pd.DataFrame(equity_points)


def max_streak(values: pd.Series, positive: bool) -> int:
    best = run = 0
    for val in values:
        hit = val > 0 if positive else val < 0
        run = run + 1 if hit else 0
        best = max(best, run)
    return best


def metrics(trades: pd.DataFrame, equity_curve: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> dict:
    days = max((end - start).total_seconds() / 86400, 1 / 24)
    if trades.empty:
        return {
            "trades": 0,
            "net_profit": 0.0,
            "profit_factor": 0.0,
            "win_rate": 0.0,
            "expectancy": 0.0,
            "max_drawdown": 0.0,
            "trades_per_day": 0.0,
        }
    pnl = trades["net_pnl"]
    wins = pnl[pnl > 0]
    losses = pnl[pnl < 0]
    gross_profit = wins.sum()
    gross_loss = losses.sum()
    eq = equity_curve["equity"] if not equity_curve.empty else pd.Series([10_000])
    dd = eq - eq.cummax()
    ret = pnl / trades["equity"].shift(1).fillna(10_000)
    downside = ret[ret < 0]
    years = days / 365.25
    cagr = (eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1 if years > 0 and eq.iloc[-1] > 0 else np.nan
    return {
        "trades": int(len(trades)),
        "net_profit": float(pnl.sum()),
        "gross_profit": float(gross_profit),
        "gross_loss": float(gross_loss),
        "profit_factor": float(gross_profit / abs(gross_loss)) if gross_loss < 0 else float("inf"),
        "win_rate": float((pnl > 0).mean()),
        "avg_win": float(wins.mean()) if len(wins) else 0.0,
        "avg_loss": float(losses.mean()) if len(losses) else 0.0,
        "expectancy": float(pnl.mean()),
        "expectancy_r": float(trades["r_multiple"].mean()),
        "risk_reward": float(abs(wins.mean() / losses.mean())) if len(wins) and len(losses) else 0.0,
        "sharpe": float(np.sqrt(365 * max(len(trades) / days, 1)) * ret.mean() / ret.std()) if ret.std() else 0.0,
        "sortino": float(np.sqrt(365 * max(len(trades) / days, 1)) * ret.mean() / downside.std()) if downside.std() else 0.0,
        "max_drawdown": float(dd.min()),
        "max_drawdown_pct": float((eq / eq.cummax() - 1).min()),
        "recovery_factor": float(pnl.sum() / abs(dd.min())) if dd.min() < 0 else 0.0,
        "cagr": float(cagr) if np.isfinite(cagr) else np.nan,
        "trades_per_day": float(len(trades) / days),
        "avg_holding_minutes": float(trades["holding_minutes"].mean()),
        "max_consecutive_losses": max_streak(pnl, positive=False),
        "max_consecutive_wins": max_streak(pnl, positive=True),
        "best_day": float(trades.assign(day=trades["exit_time"].dt.date).groupby("day")["net_pnl"].sum().max()),
        "worst_day": float(trades.assign(day=trades["exit_time"].dt.date).groupby("day")["net_pnl"].sum().min()),
    }


def candidate_specs() -> list[StrategySpec]:
    specs: list[StrategySpec] = []
    for rr in [1.0, 1.5, 2.0, 3.0]:
        for stop_atr in [0.9, 1.2, 1.6]:
            for adx_min in [14, 18, 24]:
                specs.append(
                    StrategySpec(
                        "breakout_pullback",
                        {
                            "rr": rr,
                            "stop_atr": stop_atr,
                            "adx_min": adx_min,
                            "atr_mult": 0.08,
                            "compression_rank": 0.55,
                            "expansion_rank": 0.55,
                            "swing_lookback": 12,
                            "ema_trail": rr >= 3.0,
                        },
                    )
                )
    for rr in [1.0, 1.5, 2.0]:
        for lookback in [10, 20, 35]:
            for stop_atr in [0.8, 1.1, 1.4]:
                specs.append(
                    StrategySpec(
                        "sweep_reversal",
                        {
                            "rr": rr,
                            "stop_atr": stop_atr,
                            "lookback": lookback,
                            "sweep_atr": 0.03,
                            "rsi_long_max": 45,
                            "rsi_short_min": 55,
                            "atr_rank_max": 0.85,
                            "swing_lookback": 8,
                        },
                    )
                )
    for rr in [0.8, 1.0, 1.3, 1.5]:
        for atr_dev in [0.8, 1.2, 1.6]:
            specs.append(
                StrategySpec(
                    "vwap_mean_reversion",
                    {
                        "rr": rr,
                        "stop_atr": 1.0,
                        "atr_dev": atr_dev,
                        "adx_max": 24,
                        "atr_rank_max": 0.70,
                        "swing_lookback": 8,
                    },
                )
            )
    for rr in [1.5, 2.0, 3.0, 4.0]:
        for stop_atr in [1.0, 1.4, 1.8, 2.2]:
            for adx_min in [14, 18, 24]:
                for pullback_atr in [0.0, 0.35, 0.70]:
                    specs.append(
                        StrategySpec(
                            "trend_pullback",
                            {
                                "rr": rr,
                                "stop_atr": stop_atr,
                                "adx_min": adx_min,
                                "pullback_atr": pullback_atr,
                                "trend_gap": 0.0005,
                                "atr_rank_min": 0.15,
                                "atr_rank_max": 0.95,
                                "swing_lookback": 20,
                                "ema_trail": rr >= 3.0,
                            },
                        )
                    )
    return specs


def split_is_oos(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    cut = int(len(df) * 0.70)
    return df.iloc[:cut].copy(), df.iloc[cut:].copy()


def select_best(candidates: pd.DataFrame) -> pd.Series:
    viable = candidates[(candidates["trades"] >= 8) & (candidates["profit_factor"] > 1.0)].copy()
    if viable.empty:
        viable = candidates.copy()
    viable["score"] = (
        viable["expectancy_r"].fillna(-9)
        + 0.15 * np.log1p(viable["trades"])
        + 0.25 * viable["profit_factor"].replace(np.inf, 5).clip(0, 5)
        + viable["max_drawdown_pct"].fillna(-1).clip(-1, 0)
    )
    return viable.sort_values("score", ascending=False).iloc[0]


def evaluate_specs(df: pd.DataFrame, specs: list[StrategySpec], costs: CostSpec, config: BacktestConfig) -> pd.DataFrame:
    rows = []
    for k, spec in enumerate(specs):
        trades, eq = backtest(df, spec, costs, config)
        m = metrics(trades, eq, df["time"].iloc[0], df["time"].iloc[-1])
        rows.append({"id": k, "name": spec.name, "params": json.dumps(spec.params, sort_keys=True), **m})
    return pd.DataFrame(rows)


def monte_carlo(trades: pd.DataFrame, initial_equity: float, runs: int = 2_000, seed: int = 7) -> dict:
    if trades.empty:
        return {}
    rng = random.Random(seed)
    pnl = trades["net_pnl"].tolist()
    ruin_threshold = initial_equity * 0.80
    finals = []
    dds = []
    ruins = 0
    for _ in range(runs):
        sample = [rng.choice(pnl) for _ in pnl]
        eq = np.array([initial_equity] + list(initial_equity + np.cumsum(sample)))
        dd = (eq / np.maximum.accumulate(eq) - 1).min()
        finals.append(eq[-1])
        dds.append(dd)
        ruins += bool(eq.min() <= ruin_threshold)
    return {
        "runs": runs,
        "median_final_equity": float(np.median(finals)),
        "p05_final_equity": float(np.percentile(finals, 5)),
        "p95_final_equity": float(np.percentile(finals, 95)),
        "median_max_drawdown_pct": float(np.median(dds)),
        "p05_max_drawdown_pct": float(np.percentile(dds, 5)),
        "probability_20pct_ruin": float(ruins / runs),
    }


def walk_forward(df: pd.DataFrame, specs: list[StrategySpec], costs: CostSpec, config: BacktestConfig) -> pd.DataFrame:
    rows = []
    days = sorted(pd.Series(df["time"].dt.floor("D").unique()).dropna())
    for start_idx in range(0, max(len(days) - 3, 0)):
        train_days = days[start_idx : start_idx + 3]
        test_day = days[start_idx + 3] if start_idx + 3 < len(days) else None
        if test_day is None:
            continue
        train = df[df["time"].dt.floor("D").isin(train_days)].copy()
        test = df[df["time"].dt.floor("D") == test_day].copy()
        if len(train) < 500 or len(test) < 100:
            continue
        train_eval = evaluate_specs(train, specs, costs, config)
        best = select_best(train_eval)
        spec = specs[int(best["id"])]
        trades, eq = backtest(test, spec, costs, config)
        m = metrics(trades, eq, test["time"].iloc[0], test["time"].iloc[-1])
        rows.append(
            {
                "train_start": str(pd.Timestamp(train_days[0]).date()),
                "train_end": str(pd.Timestamp(train_days[-1]).date()),
                "test_day": str(pd.Timestamp(test_day).date()),
                "selected_strategy": spec.name,
                "selected_params": json.dumps(spec.params, sort_keys=True),
                **m,
            }
        )
    return pd.DataFrame(rows)


def sensitivity(df: pd.DataFrame, spec: StrategySpec, config: BacktestConfig) -> pd.DataFrame:
    rows = []
    for fee in [2.0, 4.0, 6.0]:
        for slip in [0, 1, 2]:
            costs = CostSpec(fee_bps_per_side=fee, slippage_ticks=slip)
            trades, eq = backtest(df, spec, costs, config)
            rows.append({"fee_bps_per_side": fee, "slippage_ticks": slip, **metrics(trades, eq, df["time"].iloc[0], df["time"].iloc[-1])})
    return pd.DataFrame(rows)


def stress_tests(df: pd.DataFrame, spec: StrategySpec, costs: CostSpec, config: BacktestConfig) -> pd.DataFrame:
    tests = {
        "base": (costs, config),
        "higher_fees": (CostSpec(6.0, costs.slippage_ticks, costs.tick_size), config),
        "higher_slippage": (CostSpec(costs.fee_bps_per_side, 2, costs.tick_size), config),
        "delayed_entry_1_bar": (costs, BacktestConfig(**{**asdict(config), "delayed_entry_bars": 1})),
        "early_exit_1_bar": (costs, BacktestConfig(**{**asdict(config), "early_exit_bars": 1})),
        "reduced_risk_025pct": (costs, BacktestConfig(**{**asdict(config), "risk_fraction": 0.0025})),
        "fixed_size_05pct": (costs, BacktestConfig(**{**asdict(config), "compound": False})),
    }
    rows = []
    for name, (c, cfg) in tests.items():
        trades, eq = backtest(df, spec, c, cfg)
        rows.append({"stress": name, **metrics(trades, eq, df["time"].iloc[0], df["time"].iloc[-1])})
    return pd.DataFrame(rows)


def distribution_tables(trades: pd.DataFrame) -> dict[str, pd.DataFrame]:
    if trades.empty:
        return {}
    t = trades.copy()
    t["exit_time"] = pd.to_datetime(t["exit_time"])
    return {
        "monthly_returns": t.assign(period=t["exit_time"].dt.to_period("M").astype(str)).groupby("period")["net_pnl"].sum().reset_index(),
        "weekly_returns": t.assign(period=t["exit_time"].dt.to_period("W").astype(str)).groupby("period")["net_pnl"].sum().reset_index(),
        "duration_distribution": t["holding_minutes"].describe(percentiles=[0.25, 0.5, 0.75, 0.9]).to_frame("holding_minutes"),
    }


def write_report(
    df: pd.DataFrame,
    is_eval: pd.DataFrame,
    oos_metrics: dict,
    wf: pd.DataFrame,
    mc: dict,
    final_spec: StrategySpec,
    final_trades: pd.DataFrame,
    final_metrics: dict,
    sens: pd.DataFrame,
    stress: pd.DataFrame,
) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    top = is_eval.sort_values(["expectancy_r", "profit_factor"], ascending=False).head(10)
    examples = final_trades.head(0) if final_trades.empty else pd.concat(
        [
            final_trades[final_trades["net_pnl"] > 0].head(2),
            final_trades[final_trades["net_pnl"] < 0].head(2),
            final_trades[final_trades["intrabar_stop"]].head(2),
        ]
    ).drop_duplicates()
    production_verdict = (
        "NO-TRADE. No tested strategy survived realistic costs in-sample and out-of-sample."
        if final_metrics.get("net_profit", 0.0) <= 0 or oos_metrics.get("net_profit", 0.0) <= 0
        else "TRADEABLE RESEARCH CANDIDATE. Continue paper/live-sim validation before capital deployment."
    )
    report = f"""# BTC 1-Minute Quant Research Report

Generated from `{DATA_PATH}`.

## Data Reality Check

- Rows after cleaning: {len(df):,}
- Period: {df['time'].iloc[0]} to {df['time'].iloc[-1]}
- Distinct trading days: {df['time'].dt.date.nunique()}
- Volume availability is partial; where volume is missing the research falls back to price/volatility proxies.
- This sample is too short to claim durable BTC edge. Treat the selected strategy as a candidate requiring more history, not a production-ready allocation.

## Strategy Concepts Tested

1. Donchian breakout after volatility compression with EMA/VWAP trend and ADX filters.
2. Liquidity-sweep reversal around recent swing highs/lows with RSI and volatility filters.
3. VWAP/Bollinger mean reversion in low-ADX, low-volatility regimes.
4. EMA/MACD trend pullback continuation with ADX and volatility-regime filters.

All tests enter on the next candle open after the signal and use intrabar high/low stop detection. If stop and target are both touched in the same candle, the stop is counted first.

## Final Candidate

- Production verdict: **{production_verdict}**
- Name: `{final_spec.name}`
- Parameters: `{json.dumps(final_spec.params, sort_keys=True)}`
- Baseline costs: 0.04% per side, 1 tick slippage on entry and exit.
- Risk model: 0.5% of equity per trade, compounded.

### Why It Works

The research candidate attempts to trade only when the local microstructure is aligned with its premise. Trend breakouts require compression followed by range expansion and trend confirmation; sweep reversals require a failed break of recent structure plus RSI exhaustion; mean reversion requires low trend strength and stretched price versus VWAP/Bollinger bands. This avoids forcing one behavior onto all regimes. In this dataset, that was still not enough to overcome costs, so the robust production rule is to stand aside until longer-history validation produces positive out-of-sample expectancy.

### Favorable Conditions

- Clean directional expansion after compression.
- Moderate volatility where stops are not dominated by random one-minute wicks.
- Regimes where EMA/VWAP alignment is respected.

### Harmful Conditions

- News-driven candles with both stop and target inside the same bar.
- Choppy high-ADX false breakouts.
- Missing/low-quality volume data, because relative volume becomes less informative.

## Final Rules

The deployable rule from this research run is a capital-preservation gate: do not trade BTC M1 with the tested concepts on this dataset. The benchmark long and short entries below are generated by the selected strategy factory in `tools/btc_m1_research.py` and should be used only for further research.

- Entry: next bar open after a completed-bar signal, adjusted adversely by slippage.
- Long stop: `entry - max(entry - min(entry - stop_atr * ATR14, prior swing low), 0.25 * ATR14)`.
- Short stop: `entry + max(max(entry + stop_atr * ATR14, prior swing high) - entry, 0.25 * ATR14)`.
- Take profit: fixed `RR * initial risk`; RR is in the selected parameter set.
- Stop execution: long exits if candle low <= stop; short exits if candle high >= stop. Intrabar stops take precedence over close and over same-bar target touches.
- Position size: `units = equity * risk_fraction / abs(entry - stop)`.

## In-Sample Top 10

{top.to_markdown(index=False)}

## Out-of-Sample Result

{pd.DataFrame([oos_metrics]).to_markdown(index=False)}

## Final Full-Sample Result

{pd.DataFrame([final_metrics]).to_markdown(index=False)}

## Walk-Forward Results

{wf.to_markdown(index=False) if not wf.empty else 'Insufficient day count for meaningful walk-forward windows.'}

## Monte Carlo

{pd.DataFrame([mc]).to_markdown(index=False) if mc else 'No trades for Monte Carlo.'}

## Fee and Slippage Sensitivity

{sens.to_markdown(index=False)}

## Robustness Stress Tests

{stress.to_markdown(index=False)}

## Trade Examples

{examples[['entry_time','exit_time','side','entry','stop','target','exit','exit_reason','intrabar_stop','net_pnl','r_multiple','holding_minutes']].to_markdown(index=False) if not examples.empty else 'No examples available.'}

## Production Notes

- Add at least 6-24 months of exchange-quality BTC minute candles before risking capital.
- Re-run selection on rolling windows and require positive OOS expectancy across multiple market regimes.
- Use live bid/ask data for spread-aware execution; OHLCV slippage is only an approximation.
- Keep intrabar stop logic exactly as implemented here for one-minute BTC.
"""
    (OUT_DIR / "BTC_M1_RESEARCH_REPORT.md").write_text(report, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    args = parser.parse_args()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    df = add_features(load_candles(args.data))
    is_df, oos_df = split_is_oos(df)
    specs = candidate_specs()
    costs = CostSpec(fee_bps_per_side=4.0, slippage_ticks=1)
    config = BacktestConfig()

    is_eval = evaluate_specs(is_df, specs, costs, config)
    best_row = select_best(is_eval)
    final_spec = specs[int(best_row["id"])]

    oos_trades, oos_eq = backtest(oos_df, final_spec, costs, config)
    oos_m = metrics(oos_trades, oos_eq, oos_df["time"].iloc[0], oos_df["time"].iloc[-1])
    full_trades, full_eq = backtest(df, final_spec, costs, config)
    full_m = metrics(full_trades, full_eq, df["time"].iloc[0], df["time"].iloc[-1])
    wf = walk_forward(df, specs, costs, config)
    mc = monte_carlo(full_trades, config.initial_equity)
    sens = sensitivity(df, final_spec, config)
    stress = stress_tests(df, final_spec, costs, config)

    is_eval.to_csv(OUT_DIR / "in_sample_grid.csv", index=False)
    oos_trades.to_csv(OUT_DIR / "oos_trades.csv", index=False)
    full_trades.to_csv(OUT_DIR / "final_trades.csv", index=False)
    full_eq.to_csv(OUT_DIR / "final_equity_curve.csv", index=False)
    wf.to_csv(OUT_DIR / "walk_forward.csv", index=False)
    sens.to_csv(OUT_DIR / "sensitivity.csv", index=False)
    stress.to_csv(OUT_DIR / "stress_tests.csv", index=False)
    for name, table in distribution_tables(full_trades).items():
        table.to_csv(OUT_DIR / f"{name}.csv")
    summary = {
        "data_rows": len(df),
        "period_start": str(df["time"].iloc[0]),
        "period_end": str(df["time"].iloc[-1]),
        "final_strategy": asdict(final_spec),
        "in_sample_selected": best_row.to_dict(),
        "out_of_sample": oos_m,
        "full_sample": full_m,
        "monte_carlo": mc,
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    write_report(df, is_eval, oos_m, wf, mc, final_spec, full_trades, full_m, sens, stress)
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
