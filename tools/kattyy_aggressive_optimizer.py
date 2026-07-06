from __future__ import annotations

import itertools
import json
import math
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402
import kattyy_strategy  # noqa: E402


OUT_DIR = ROOT / "data" / "backtests" / "kattyy_aggressive_optimizer"


def load_last_10_days() -> pd.DataFrame:
    frame = app.load_saved_btcusd_candles(None, None)
    if frame.empty:
        raise RuntimeError("No BTCUSD M1 candle data found")
    end = frame["time"].max()
    start = end - pd.Timedelta(days=10)
    frame = frame[frame["time"] >= start].copy().reset_index(drop=True)
    for col in ("open", "high", "low", "close", "volume"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce").fillna(0.0)
    return frame


def strategy_grid() -> list[dict[str, Any]]:
    rows = []
    for lookback, rr, trend_filter, trend_period, buffer_pct, atr_mult, entry_mode in itertools.product(
        [3, 4, 5, 6, 8, 10],
        [0.75, 1.0, 1.25, 1.5, 2.0],
        [True, False],
        [50, 100, 200],
        [0.0, 0.02],
        [0.0, 0.25],
        ["immediate", "pullback_level"],
    ):
        rows.append(
            {
                "lookback": lookback,
                "rr": rr,
                "trend_filter": trend_filter,
                "trend_period": trend_period,
                "buffer_pct": buffer_pct,
                "atr_mult": atr_mult,
                "aggressive": True,
                "entry_mode": entry_mode,
            }
        )
    return rows


def focused_strategy_grid() -> list[dict[str, Any]]:
    rows = []
    for lookback, rr, trend_filter, trend_period, entry_mode in itertools.product(
        [3, 4, 5, 6],
        [0.75, 1.0, 1.25, 1.5],
        [True],
        [50, 100],
        ["immediate", "pullback_level"],
    ):
        rows.append(
            {
                "lookback": lookback,
                "rr": rr,
                "trend_filter": trend_filter,
                "trend_period": trend_period,
                "buffer_pct": 0.0,
                "atr_mult": 0.0,
                "aggressive": True,
                "entry_mode": entry_mode,
            }
        )
    return rows


def exit_grid() -> list[dict[str, Any]]:
    rows = [{"exit_mode": "fixed_only", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 0.0, "be_offset": 0.0}]
    for step, mult, activation in itertools.product([50.0, 100.0, 150.0], [5.0, 10.0], [50.0, 100.0]):
        rows.append({"exit_mode": "trail", "trail_step": step, "trail_mult": mult, "trail_activation": activation, "be_trigger": 0.0, "be_offset": 0.0})
    for trigger, offset in itertools.product([75.0, 100.0, 150.0], [0.0, 10.0]):
        rows.append({"exit_mode": "breakeven", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": trigger, "be_offset": offset})
    return rows


def focused_exit_grid() -> list[dict[str, Any]]:
    return [
        {"exit_mode": "fixed_only", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "trail_50x5", "trail_step": 50.0, "trail_mult": 5.0, "trail_activation": 50.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "trail_75x5", "trail_step": 75.0, "trail_mult": 5.0, "trail_activation": 75.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "trail_100x5", "trail_step": 100.0, "trail_mult": 5.0, "trail_activation": 100.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "trail_100x10", "trail_step": 100.0, "trail_mult": 10.0, "trail_activation": 100.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "be_75", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 75.0, "be_offset": 0.0},
        {"exit_mode": "be_100_10", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 100.0, "be_offset": 10.0},
    ]


def utc_hour(frame: pd.DataFrame) -> pd.Series:
    times = pd.to_datetime(frame["time"], errors="coerce")
    if times.dt.tz is None:
        times = times.dt.tz_localize("Asia/Kolkata", nonexistent="shift_forward", ambiguous="NaT")
    return times.dt.tz_convert("UTC").dt.hour


def filters(frame: pd.DataFrame) -> dict[str, pd.Series]:
    hour = utc_hour(frame)
    volume = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0)
    avg20 = volume.shift(1).rolling(20).mean()
    avg50 = volume.shift(1).rolling(50).mean()
    base = {
        "all": pd.Series(True, index=frame.index),
        "asian_00_08": hour.between(0, 7),
        "london_08_16": hour.between(8, 15),
        "newyork_13_21": hour.between(13, 20),
        "overlap_13_16": hour.between(13, 15),
        "all_vol_1.5x_avg20": volume >= 1.5 * avg20,
        "all_vol_2x_avg20": volume >= 2.0 * avg20,
        "all_vol_2.5x_avg20": volume >= 2.5 * avg20,
        "all_vol_2x_avg50": volume >= 2.0 * avg50,
        "asian_vol_2x_avg20": hour.between(0, 7) & (volume >= 2.0 * avg20),
        "asian_vol_2.5x_avg20": hour.between(0, 7) & (volume >= 2.5 * avg20),
        "ny_vol_2x_avg20": hour.between(13, 20) & (volume >= 2.0 * avg20),
    }
    return {name: series.fillna(False) for name, series in base.items()}


def signal_frame(frame: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    out = kattyy_strategy._build_breakout_frame(
        frame,
        int(params["lookback"]),
        int(params["trend_period"]),
        float(params["buffer_pct"]) / 100.0,
        float(params["atr_mult"]),
    )
    if bool(params["trend_filter"]):
        out["longSignal"] = out["longSignal"] & ((out["close"] >= out["EMA"]) | out["trend_rising"])
        out["shortSignal"] = out["shortSignal"] & ((out["close"] <= out["EMA"]) | out["trend_falling"])
    momentum_long = (out["close"] > out["EMA"]) & (out["close"] > out["prev_close"]) & out["green_candle"]
    momentum_short = (out["close"] < out["EMA"]) & (out["close"] < out["prev_close"]) & out["red_candle"]
    if bool(params["trend_filter"]):
        momentum_long = momentum_long & out["trend_rising"]
        momentum_short = momentum_short & out["trend_falling"]
    out["longSignal"] = out["longSignal"] | momentum_long
    out["shortSignal"] = out["shortSignal"] | momentum_short
    return out


def trade_stats(pnls: list[float], starting_capital: float) -> dict[str, Any]:
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = sum(losses)
    expectancy = sum(pnls) / len(pnls) if pnls else 0.0
    if len(pnls) > 1:
        mean = expectancy
        variance = sum((p - mean) ** 2 for p in pnls) / (len(pnls) - 1)
        sharpe = (mean / math.sqrt(variance)) * math.sqrt(len(pnls)) if variance > 0 else 0.0
    else:
        sharpe = 0.0
    return {
        "total_trades": len(pnls),
        "win_rate": round(len(wins) / len(pnls) * 100.0, 2) if pnls else 0.0,
        "net_pnl": round(sum(pnls), 2),
        "profit_factor": round(gross_profit / abs(gross_loss), 2) if gross_loss else round(gross_profit, 2) if gross_profit else 0.0,
        "expectancy": round(expectancy, 2),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "sharpe": round(sharpe, 2),
        "return_pct": round(sum(pnls) / starting_capital * 100.0, 2) if starting_capital else 0.0,
    }


def run_one(frame: pd.DataFrame, params: dict[str, Any], exit_cfg: dict[str, Any], allowed: pd.Series, lot: float, starting_capital: float) -> dict[str, Any]:
    opens = frame["open"].to_numpy(dtype=float)
    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)
    long_signals = frame["longSignal"].to_numpy(dtype=bool)
    short_signals = frame["shortSignal"].to_numpy(dtype=bool)
    upper = frame["upper_threshold"].to_numpy(dtype=float)
    lower = frame["lower_threshold"].to_numpy(dtype=float)
    allowed_entries = allowed.reindex(frame.index, fill_value=False).to_numpy(dtype=bool)
    slippage = 0.01
    fee_pct = 0.04 / 100.0
    trail_distance = float(exit_cfg["trail_step"]) * float(exit_cfg["trail_mult"]) * 0.01
    trail_activation = float(exit_cfg["trail_activation"])
    be_trigger = float(exit_cfg["be_trigger"])
    be_offset = float(exit_cfg["be_offset"])
    position: dict[str, float | str] | None = None
    pnls: list[float] = []
    capital = starting_capital
    peak = starting_capital
    max_drawdown = 0.0
    last_exit_side: str | None = None
    reentry_reset = {"LONG": True, "SHORT": True}

    for i in range(1, len(frame) - 1):
        high = highs[i]
        low = lows[i]
        if position is None:
            if params["entry_mode"] == "pullback_level":
                if not reentry_reset["LONG"] and low <= upper[i]:
                    reentry_reset["LONG"] = True
                if not reentry_reset["SHORT"] and high >= lower[i]:
                    reentry_reset["SHORT"] = True
            desired = "LONG" if long_signals[i] else "SHORT" if short_signals[i] else None
            if not desired or not allowed_entries[i]:
                continue
            if params["entry_mode"] == "pullback_level" and last_exit_side == desired and not reentry_reset[desired]:
                continue
            if desired == "LONG":
                entry = opens[i + 1] + slippage
                stop = lows[i]
                risk = entry - stop
                if risk <= 0 or not math.isfinite(risk):
                    continue
                position = {"side": "LONG", "entry": entry, "sl": stop, "tp": entry + risk * float(params["rr"]), "trail_ref": entry}
            else:
                entry = opens[i + 1] - slippage
                stop = highs[i]
                risk = stop - entry
                if risk <= 0 or not math.isfinite(risk):
                    continue
                position = {"side": "SHORT", "entry": entry, "sl": stop, "tp": entry - risk * float(params["rr"]), "trail_ref": entry}
            continue

        side = str(position["side"])
        entry = float(position["entry"])
        stop = float(position["sl"])
        tp = float(position["tp"])
        exit_price = None
        if side == "LONG":
            if low <= stop:
                exit_price = stop - slippage
            elif high >= tp:
                exit_price = tp - slippage
            else:
                if be_trigger > 0 and high - entry >= be_trigger:
                    position["sl"] = max(stop, round(entry + be_offset, 2))
                if trail_distance > 0 and high - entry >= trail_activation:
                    position["trail_ref"] = max(float(position["trail_ref"]), high)
                    position["sl"] = max(float(position["sl"]), round(float(position["trail_ref"]) - trail_distance, 2))
                continue
            gross = (exit_price - entry) * lot
        else:
            if high >= stop:
                exit_price = stop + slippage
            elif low <= tp:
                exit_price = tp + slippage
            else:
                if be_trigger > 0 and entry - low >= be_trigger:
                    position["sl"] = min(stop, round(entry - be_offset, 2))
                if trail_distance > 0 and entry - low >= trail_activation:
                    position["trail_ref"] = min(float(position["trail_ref"]), low)
                    position["sl"] = min(float(position["sl"]), round(float(position["trail_ref"]) + trail_distance, 2))
                continue
            gross = (entry - exit_price) * lot

        fee = (abs(entry) + abs(float(exit_price))) * lot * fee_pct
        pnl = gross - fee
        pnls.append(pnl)
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        last_exit_side = side
        if params["entry_mode"] == "pullback_level":
            reentry_reset[side] = False
        position = None
        if capital <= 0:
            break

    stats = trade_stats(pnls, starting_capital)
    trades_per_day = round(stats["total_trades"] / 10.0, 2)
    score = (
        min(stats["profit_factor"], 3.0) * 35.0
        + stats["expectancy"] * 3.0
        + stats["sharpe"] * 8.0
        + min(stats["total_trades"], 120) * 0.25
        + stats["net_pnl"] / 20.0
        - max_drawdown / 30.0
    )
    return {
        **params,
        **exit_cfg,
        **stats,
        "max_drawdown": round(max_drawdown, 2),
        "trades_per_day": trades_per_day,
        "score": round(score, 4),
    }


def main() -> None:
    focused = "--focused" in sys.argv
    started = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    frame = load_last_10_days()
    lot = 0.2
    starting_capital = 1000.0
    filter_map = filters(frame)
    rows = []
    strategies = focused_strategy_grid() if focused else strategy_grid()
    exits = focused_exit_grid() if focused else exit_grid()
    for idx, params in enumerate(strategies, start=1):
        prepared = signal_frame(frame, params)
        for exit_cfg in exits:
            for filter_name, allowed in filter_map.items():
                result = run_one(prepared, params, exit_cfg, allowed, lot, starting_capital)
                rows.append({"filter": filter_name, **result})
        if idx % 50 == 0:
            print(f"{idx}/{len(strategies)} strategies evaluated", flush=True)
    ranked = pd.DataFrame(rows).sort_values("score", ascending=False).reset_index(drop=True)
    ranked.insert(0, "rank", range(1, len(ranked) + 1))
    ranked.to_csv(OUT_DIR / "aggressive_grid_results.csv", index=False)
    top = ranked.head(50)
    top.to_csv(OUT_DIR / "aggressive_top50.csv", index=False)
    report = {
        "data_from": str(frame["time"].iloc[0]),
        "data_to": str(frame["time"].iloc[-1]),
        "candles": len(frame),
        "strategies": len(strategies),
        "exits": len(exits),
        "filters": len(filter_map),
        "focused": focused,
        "combinations": len(ranked),
        "seconds": round(time.time() - started, 2),
        "best": top.iloc[0].to_dict() if not top.empty else None,
    }
    (OUT_DIR / "aggressive_summary.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
