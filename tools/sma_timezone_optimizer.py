from __future__ import annotations

import argparse
import csv
import datetime as dt
import itertools
import json
import math
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


STARTING_CAPITAL = 1000.0
POINT_SIZE = 1.0
SLIPPAGE_TICKS = 0

OUT_DIR = ROOT / "data" / "backtests" / "sma_timezone_optimizer"

SESSION_WINDOWS = {
    "Asian": ("04:00", "00:59"),
    "London": ("13:00", "23:59"),
    "NewYork": ("00:00", "03:00"),
}

SMA_LENGTHS = [50, 75, 100, 200]
CONFIRM_POINTS = [50]
TP_POINTS = [400, 800]
SL_POINTS = [100, 150]
TRAILING_POINTS = [0, 150]
COOLDOWN_MINUTES = [0, 40, 120]

TIMEZONES = list(app.SMA_SESSION_TIMEZONES.keys())


def parse_hhmm(value: str) -> int:
    hour, minute = value.split(":", 1)
    return int(hour) * 60 + int(minute)


def session_allows_minute(current: int, start: int, end: int) -> bool:
    end_inclusive = end + 1
    if start == end_inclusive:
        return True
    if start < end_inclusive:
        return start <= current < end_inclusive
    return current >= start or current < end_inclusive


SESSION_MINUTES = [(name, parse_hhmm(start), parse_hhmm(end)) for name, (start, end) in SESSION_WINDOWS.items()]


def timezone_for_label(label: str) -> dt.tzinfo:
    if label == "Exchange Server":
        try:
            offset = float(app.config.get("mt5_server_utc_offset_hours", 3) or 3)
        except (TypeError, ValueError):
            offset = 3.0
        return dt.timezone(dt.timedelta(hours=offset))
    zone_name = app.SMA_SESSION_TIMEZONES.get(label, label)
    return ZoneInfo(zone_name)


def load_frame(months: int, ensure_data: bool) -> pd.DataFrame:
    if ensure_data:
        status = app.ensure_historical_btcusd_candles(months=months)
        print(json.dumps({"data_refresh": status}, indent=2))
    path = app.candle_csv_path("BTCUSD", "M1")
    frame = pd.read_csv(path)
    frame["time"] = pd.to_datetime(frame["date"].astype(str) + " " + frame["time"].astype(str), errors="coerce")
    for col in ("open", "high", "low", "close", "volume", "atr"):
        if col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=["time", "open", "high", "low", "close"]).sort_values("time").drop_duplicates("time")
    frame = frame.reset_index(drop=True)
    if len(frame) == 0:
        raise RuntimeError(f"No usable candles in {path}")
    end = frame["time"].max()
    start = end - pd.Timedelta(days=31 * months)
    frame = frame[frame["time"] >= start].reset_index(drop=True)
    return frame


def pct(value: float, base: float = STARTING_CAPITAL) -> float:
    return round(value / base * 100.0, 2) if base else 0.0


def profit_factor(gross_profit: float, gross_loss: float) -> float:
    if gross_loss == 0:
        return round(gross_profit, 2) if gross_profit else 0.0
    return round(gross_profit / abs(gross_loss), 2)


def compute_stats(trades: list[dict[str, Any]], capital: float, max_drawdown: float, commission: float) -> dict[str, Any]:
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_profit = sum(float(t["pnl"]) for t in wins)
    gross_loss = sum(float(t["pnl"]) for t in losses)
    net_pnl = capital - STARTING_CAPITAL
    count = len(trades)
    return {
        "trades": count,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / count * 100.0, 2) if count else 0.0,
        "net_pnl": round(net_pnl, 2),
        "return_pct": pct(net_pnl),
        "max_drawdown": round(max_drawdown, 2),
        "max_drawdown_pct": pct(max_drawdown),
        "profit_factor": profit_factor(gross_profit, gross_loss),
        "expectancy": round(net_pnl / count, 2) if count else 0.0,
        "avg_win": round(gross_profit / len(wins), 2) if wins else 0.0,
        "avg_loss": round(gross_loss / len(losses), 2) if losses else 0.0,
        "total_commission": round(commission, 2),
        "final_capital": round(capital, 2),
    }


def signal_frame(frame: pd.DataFrame, sma_length: int, confirm: float) -> pd.DataFrame:
    return app.sma_signal_frame(
        frame,
        {
            "sma_length": sma_length,
            "sma_source": "close",
            "sma_offset": 0,
            "sma_confirm_points": confirm,
            "sma_point_size": POINT_SIZE,
        },
    )


def allowed_timezones_for_signal(signal_time: pd.Timestamp) -> tuple[str, ...]:
    if signal_time.tzinfo is None:
        signal_time = signal_time.tz_localize(app.INDIA_TZ)
    allowed: list[str] = []
    for label in TIMEZONES:
        local = signal_time.tz_convert(timezone_for_label(label))
        current = int(local.hour) * 60 + int(local.minute)
        if any(session_allows_minute(current, start, end) for _, start, end in SESSION_MINUTES):
            allowed.append(label)
    return tuple(allowed)


def build_potential_trades(
    frame: pd.DataFrame,
    sma_length: int,
    confirm: float,
    tp_points: float,
    sl_points: float,
    trailing_points: float,
    lot_size: float,
) -> list[dict[str, Any]]:
    sf = signal_frame(frame, sma_length, confirm)
    opens = sf["open"].to_numpy(dtype=float)
    highs = sf["high"].to_numpy(dtype=float)
    lows = sf["low"].to_numpy(dtype=float)
    times = sf["time"].tolist()
    long_signals = sf["longSignal"].fillna(False).to_numpy(dtype=bool)
    short_signals = sf["shortSignal"].fillna(False).to_numpy(dtype=bool)
    signal_indices = [i for i in range(1, len(sf) - 1) if long_signals[i] or short_signals[i]]

    slippage_points = app.backtest_slippage_points(SLIPPAGE_TICKS)
    commission_per_trade = app.backtest_commission_per_trade(lot_size)
    tp_distance = float(tp_points) * POINT_SIZE
    sl_distance = float(sl_points) * POINT_SIZE
    trail_distance = float(trailing_points) * POINT_SIZE
    potentials: list[dict[str, Any]] = []

    for signal_index in signal_indices:
        entry_index = signal_index + 1
        signal_time = pd.Timestamp(times[signal_index])
        entry_time = pd.Timestamp(times[entry_index])
        side = "LONG" if long_signals[signal_index] else "SHORT"
        if side == "LONG":
            entry = opens[entry_index] + slippage_points
            stop_loss = entry - sl_distance
            take_profit = entry + tp_distance
            trail_reference = entry
        else:
            entry = opens[entry_index] - slippage_points
            stop_loss = entry + sl_distance
            take_profit = entry - tp_distance
            trail_reference = entry

        high_slice = highs[entry_index:]
        low_slice = lows[entry_index:]
        if trail_distance > 0:
            if side == "LONG":
                previous_reference = np.maximum.accumulate(np.concatenate(([entry], high_slice[:-1])))
                stop_levels = np.maximum(stop_loss, np.round(previous_reference - trail_distance, 2))
                stop_hits = low_slice <= stop_levels
                target_hits = high_slice >= take_profit
            else:
                previous_reference = np.minimum.accumulate(np.concatenate(([entry], low_slice[:-1])))
                stop_levels = np.minimum(stop_loss, np.round(previous_reference + trail_distance, 2))
                stop_hits = high_slice >= stop_levels
                target_hits = low_slice <= take_profit
        else:
            stop_levels = np.full(len(high_slice), stop_loss)
            stop_hits = low_slice <= stop_loss if side == "LONG" else high_slice >= stop_loss
            target_hits = high_slice >= take_profit if side == "LONG" else low_slice <= take_profit

        any_exit = stop_hits | target_hits
        hit_positions = np.flatnonzero(any_exit)
        if len(hit_positions) == 0:
            continue
        hit_pos = int(hit_positions[0])
        exit_index = entry_index + hit_pos
        if bool(stop_hits[hit_pos]):
            exit_price = float(stop_levels[hit_pos] - slippage_points if side == "LONG" else stop_levels[hit_pos] + slippage_points)
            exit_reason = "SL"
        else:
            exit_price = float(take_profit - slippage_points if side == "LONG" else take_profit + slippage_points)
            exit_reason = "TP"
        raw_pnl = exit_price - entry if side == "LONG" else entry - exit_price
        gross_pnl = raw_pnl * lot_size
        commission = app.backtest_trade_cost(entry, exit_price, lot_size, commission_per_trade)
        potentials.append(
            {
                "signal_index": signal_index,
                "entry_index": entry_index,
                "exit_index": exit_index,
                "signal_time": signal_time,
                "entry_time": entry_time,
                "exit_time": pd.Timestamp(times[exit_index]),
                "allowed_timezones": allowed_timezones_for_signal(signal_time),
                "type": side,
                "entry_price": round(float(entry), 2),
                "exit_price": round(exit_price, 2),
                "exit_reason": exit_reason,
                "gross_pnl": float(round(gross_pnl, 2)),
                "commission": float(round(commission, 2)),
                "pnl": float(round(gross_pnl - commission, 2)),
            }
        )
    return potentials


def evaluate_potentials(potentials: list[dict[str, Any]], timezone_label: str, cooldown_minutes: float) -> dict[str, Any]:
    capital = STARTING_CAPITAL
    peak = capital
    max_drawdown = 0.0
    commission = 0.0
    next_available_index = 1
    cooldown_until: pd.Timestamp | None = None
    trades: list[dict[str, Any]] = []
    cooldown_delta = pd.Timedelta(minutes=float(cooldown_minutes))

    for candidate in potentials:
        if int(candidate["signal_index"]) < next_available_index:
            continue
        if timezone_label not in candidate["allowed_timezones"]:
            continue
        entry_time = candidate["entry_time"]
        if cooldown_until is not None and entry_time < cooldown_until:
            continue
        pnl = float(candidate["pnl"])
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        commission += float(candidate["commission"])
        trades.append(
            {
                "entry_time": entry_time.isoformat(),
                "exit_time": candidate["exit_time"].isoformat(),
                "type": candidate["type"],
                "entry_price": candidate["entry_price"],
                "exit_price": candidate["exit_price"],
                "exit_reason": candidate["exit_reason"],
                "gross_pnl": candidate["gross_pnl"],
                "commission": candidate["commission"],
                "pnl": round(pnl, 2),
                "capital": round(capital, 2),
            }
        )
        next_available_index = int(candidate["exit_index"]) + 1
        if candidate["exit_reason"] == "SL" and cooldown_minutes > 0:
            cooldown_until = candidate["exit_time"] + cooldown_delta
        if capital <= 0:
            break
    return {"summary": compute_stats(trades, capital, max_drawdown, commission), "trades": trades}


def summarize_group(rows: list[dict[str, Any]], group_key: str, min_trades: int = 20) -> list[dict[str, Any]]:
    out = []
    for value in sorted({row[group_key] for row in rows}, key=str):
        subset = [row for row in rows if row[group_key] == value]
        best = max(subset, key=lambda r: (r["net_pnl"], r["profit_factor"], r["trades"]))
        robust_subset = [row for row in subset if int(row["trades"]) >= min_trades]
        robust = max(robust_subset, key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"])) if robust_subset else best
        worst = min(subset, key=lambda r: (r["net_pnl"], r["profit_factor"]))
        out.append(
            {
                group_key: value,
                "robust_net_pnl": robust["net_pnl"],
                "robust_trades": robust["trades"],
                "robust_params": params_label(robust),
                "best_net_pnl": best["net_pnl"],
                "best_trades": best["trades"],
                "best_params": params_label(best),
                "worst_net_pnl": worst["net_pnl"],
                "worst_trades": worst["trades"],
                "worst_params": params_label(worst),
            }
        )
    return sorted(out, key=lambda r: r["robust_net_pnl"], reverse=True)


def params_label(row: dict[str, Any]) -> str:
    return (
        f"TZ={row['timezone']} SMA{row['sma_length']} C{row['confirm_points']} "
        f"TP{row['tp_points']} SL{row['sl_points']} TR{row['trailing_points']} CD{row['cooldown_minutes']}"
    )


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def markdown_table(rows: list[dict[str, Any]], columns: list[str], limit: int = 20) -> str:
    shown = rows[:limit]
    if not shown:
        return "_No rows._"
    header = "| " + " | ".join(columns) + " |"
    sep = "| " + " | ".join(["---"] * len(columns)) + " |"
    body = ["| " + " | ".join(str(row.get(col, "")) for col in columns) + " |" for row in shown]
    return "\n".join([header, sep, *body])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--months", type=int, default=3)
    parser.add_argument("--ensure-data", action="store_true")
    parser.add_argument("--min-trades", type=int, default=20)
    args = parser.parse_args()

    app.load_config()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    frame = load_frame(months=args.months, ensure_data=args.ensure_data)
    lot_size = app.backtest_lot_size()

    results: list[dict[str, Any]] = []
    best_trades: list[dict[str, Any]] = []
    best_key: tuple[Any, ...] | None = None
    combo_count = (
        len(SMA_LENGTHS)
        * len(CONFIRM_POINTS)
        * len(TP_POINTS)
        * len(SL_POINTS)
        * len(TRAILING_POINTS)
        * len(TIMEZONES)
        * len(COOLDOWN_MINUTES)
    )
    completed = 0
    potential_sets = len(SMA_LENGTHS) * len(CONFIRM_POINTS) * len(TP_POINTS) * len(SL_POINTS) * len(TRAILING_POINTS)
    built = 0

    for sma_length, confirm, tp, sl, trail in itertools.product(SMA_LENGTHS, CONFIRM_POINTS, TP_POINTS, SL_POINTS, TRAILING_POINTS):
        built += 1
        potentials = build_potential_trades(frame, sma_length, confirm, tp, sl, trail, lot_size)
        for timezone_label, cooldown in itertools.product(TIMEZONES, COOLDOWN_MINUTES):
            completed += 1
            result = evaluate_potentials(potentials, timezone_label, cooldown)
            row = {
                "timezone": timezone_label,
                "sma_length": sma_length,
                "confirm_points": confirm,
                "tp_points": tp,
                "sl_points": sl,
                "trailing_points": trail,
                "cooldown_minutes": cooldown,
                **result["summary"],
            }
            results.append(row)
            key = (row["net_pnl"], row["profit_factor"], row["trades"], -row["max_drawdown"])
            if best_key is None or key > best_key:
                best_key = key
                best_trades = result["trades"]
        if built % 100 == 0:
            print(f"Built {built}/{potential_sets} potential sets; evaluated {completed}/{combo_count}")

    results_sorted = sorted(results, key=lambda r: (r["net_pnl"], r["profit_factor"], r["trades"]), reverse=True)
    robust_sorted = sorted(
        [r for r in results if int(r["trades"]) >= args.min_trades],
        key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"]),
        reverse=True,
    )
    worst_sorted = sorted(results, key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"]))
    best = results_sorted[0]
    best_robust = robust_sorted[0] if robust_sorted else best
    worst = worst_sorted[0]

    timezone_summary = summarize_group(results, "timezone", args.min_trades)
    sma_summary = summarize_group(results, "sma_length", args.min_trades)
    cooldown_summary = summarize_group(results, "cooldown_minutes", args.min_trades)
    tp_summary = summarize_group(results, "tp_points", args.min_trades)
    sl_summary = summarize_group(results, "sl_points", args.min_trades)
    trailing_summary = summarize_group(results, "trailing_points", args.min_trades)

    write_csv(OUT_DIR / "all_combinations.csv", results_sorted)
    write_csv(OUT_DIR / "top_robust_combinations.csv", robust_sorted[:300])
    write_csv(OUT_DIR / "worst_combinations.csv", worst_sorted[:100])
    write_csv(OUT_DIR / "timezone_summary.csv", timezone_summary)
    write_csv(OUT_DIR / "sma_summary.csv", sma_summary)
    write_csv(OUT_DIR / "cooldown_summary.csv", cooldown_summary)
    write_csv(OUT_DIR / "tp_summary.csv", tp_summary)
    write_csv(OUT_DIR / "sl_summary.csv", sl_summary)
    write_csv(OUT_DIR / "trailing_summary.csv", trailing_summary)
    write_csv(OUT_DIR / "best_trades.csv", best_trades)

    report = f"""# SMA Timezone Optimizer

Generated: {dt.datetime.now().isoformat(timespec='seconds')}

## Dataset

- Source: `{app.candle_csv_path('BTCUSD', 'M1')}`
- Candle rows used: {len(frame)}
- Date range used: {frame['time'].iloc[0]} to {frame['time'].iloc[-1]} IST
- Strategy: SMA close source, offset 0, M1 candles, next-open entry after confirmation candle.
- Sessions from image: Asian 04:00-00:59, London 13:00-23:59, New York 00:00-03:00.
- Lot size: {lot_size}
- Starting capital: {STARTING_CAPITAL}
- Commission model: {app.backtest_commission_per_trade(lot_size)} per completed trade.
- Slippage ticks: {SLIPPAGE_TICKS}

## Sweep

- Timezones: {', '.join(TIMEZONES)}
- SMA lengths: {SMA_LENGTHS}
- Confirm points: {CONFIRM_POINTS}
- TP points: {TP_POINTS}
- SL points: {SL_POINTS}
- Trailing SL points: {TRAILING_POINTS}
- Cooldown minutes: {COOLDOWN_MINUTES}
- Total combinations: {len(results)}
- Robust threshold: {args.min_trades} trades

## Best Overall

{json.dumps(best, indent=2)}

## Best Robust

{json.dumps(best_robust, indent=2)}

## Worst Overall

{json.dumps(worst, indent=2)}

## Top Robust Combinations

{markdown_table(robust_sorted, ['timezone','sma_length','confirm_points','tp_points','sl_points','trailing_points','cooldown_minutes','trades','win_rate','net_pnl','max_drawdown','profit_factor','expectancy'], 25)}

## Worst Combinations

{markdown_table(worst_sorted, ['timezone','sma_length','confirm_points','tp_points','sl_points','trailing_points','cooldown_minutes','trades','win_rate','net_pnl','max_drawdown','profit_factor','expectancy'], 15)}

## Timezone Summary

{markdown_table(timezone_summary, ['timezone','robust_net_pnl','robust_trades','robust_params','best_net_pnl','best_trades','best_params','worst_net_pnl','worst_trades','worst_params'], 20)}

## SMA Summary

{markdown_table(sma_summary, ['sma_length','robust_net_pnl','robust_trades','robust_params','best_net_pnl','best_trades','best_params','worst_net_pnl','worst_trades','worst_params'], 20)}

## Exit Parameter Summary

### TP

{markdown_table(tp_summary, ['tp_points','robust_net_pnl','robust_trades','robust_params','best_net_pnl','best_trades','best_params'], 20)}

### SL

{markdown_table(sl_summary, ['sl_points','robust_net_pnl','robust_trades','robust_params','best_net_pnl','best_trades','best_params'], 20)}

### Trailing SL

{markdown_table(trailing_summary, ['trailing_points','robust_net_pnl','robust_trades','robust_params','best_net_pnl','best_trades','best_params'], 20)}

### Cooldown

{markdown_table(cooldown_summary, ['cooldown_minutes','robust_net_pnl','robust_trades','robust_params','best_net_pnl','best_trades','best_params'], 20)}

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
"""
    (OUT_DIR / "REPORT.md").write_text(report, encoding="utf-8")
    (OUT_DIR / "summary.json").write_text(
        json.dumps(
            {
                "dataset_rows": len(frame),
                "date_start": str(frame["time"].iloc[0]),
                "date_end": str(frame["time"].iloc[-1]),
                "total_combinations": len(results),
                "best": best,
                "best_robust": best_robust,
                "worst": worst,
                "out_dir": str(OUT_DIR),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"out_dir": str(OUT_DIR), "best_robust": best_robust, "worst": worst}, indent=2))


if __name__ == "__main__":
    main()
