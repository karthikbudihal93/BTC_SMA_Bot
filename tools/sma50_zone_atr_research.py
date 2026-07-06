from __future__ import annotations

import csv
import datetime as dt
import itertools
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


STARTING_CAPITAL = 1000.0
SMA_LENGTH = int(os.getenv("SMA_LENGTH", "50") or "50")
OUT_DIR = ROOT / "data" / "backtests" / f"sma{SMA_LENGTH}_zone_atr_research"
POINT_SIZE = 1.0
SLIPPAGE_TICKS = 0

ZONES = {
    "ALL": None,
    "Asia_0530_1229": (dt.time(5, 30), dt.time(12, 29, 59)),
    "London_1230_1829": (dt.time(12, 30), dt.time(18, 29, 59)),
    "NewYork_1830_2359": (dt.time(18, 30), dt.time(23, 59, 59)),
    "Overnight_0000_0529": (dt.time(0, 0), dt.time(5, 29, 59)),
}

ATR_BANDS = [
    ("ALL", None, None),
    ("ATR_0_20", 0.0, 20.0),
    ("ATR_20_30", 20.0, 30.0),
    ("ATR_30_40", 30.0, 40.0),
    ("ATR_40_55", 40.0, 55.0),
    ("ATR_55_75", 55.0, 75.0),
    ("ATR_75_100", 75.0, 100.0),
    ("ATR_100_plus", 100.0, None),
]

CONFIRM_POINTS = [0, 25, 50, 75, 100]
TP_POINTS = [200, 300, 400, 500, 600, 800]
SL_POINTS = [50, 75, 100, 125, 150, 200]
TRAILING_POINTS = [0, 100, 200, 300]


def load_frame() -> pd.DataFrame:
    path = app.candle_csv_path("BTCUSD", "M1")
    frame = pd.read_csv(path)
    frame["time"] = pd.to_datetime(frame["date"].astype(str) + " " + frame["time"].astype(str), errors="coerce")
    for col in ("open", "high", "low", "close", "volume", "atr"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=["time", "open", "high", "low", "close"]).sort_values("time").reset_index(drop=True)
    return frame


def in_zone(ts: pd.Timestamp, zone: tuple[dt.time, dt.time] | None) -> bool:
    if zone is None:
        return True
    value = ts.time()
    start, end = zone
    if start <= end:
        return start <= value <= end
    return value >= start or value <= end


def in_atr_band(value: float, min_atr: float | None, max_atr: float | None) -> bool:
    if value is None or math.isnan(value):
        return False
    if min_atr is not None and value < min_atr:
        return False
    if max_atr is not None and value >= max_atr:
        return False
    return True


def profit_factor(gross_profit: float, gross_loss: float) -> float:
    if gross_loss == 0:
        return round(gross_profit, 2) if gross_profit else 0.0
    return round(gross_profit / abs(gross_loss), 2)


def pct(value: float, base: float = STARTING_CAPITAL) -> float:
    return round((value / base) * 100.0, 2) if base else 0.0


def compute_stats(trades: list[dict[str, Any]], final_capital: float, max_drawdown: float, total_commission: float) -> dict[str, Any]:
    wins = [t for t in trades if t["pnl"] > 0]
    losses = [t for t in trades if t["pnl"] <= 0]
    gross_profit = sum(t["pnl"] for t in wins)
    gross_loss = sum(t["pnl"] for t in losses)
    net_pnl = final_capital - STARTING_CAPITAL
    total = len(trades)
    return {
        "trades": total,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / total * 100.0, 2) if total else 0.0,
        "net_pnl": round(net_pnl, 2),
        "return_pct": pct(net_pnl),
        "max_drawdown": round(max_drawdown, 2),
        "max_drawdown_pct": pct(max_drawdown),
        "profit_factor": profit_factor(gross_profit, gross_loss),
        "expectancy": round(net_pnl / total, 2) if total else 0.0,
        "avg_win": round(gross_profit / len(wins), 2) if wins else 0.0,
        "avg_loss": round(gross_loss / len(losses), 2) if losses else 0.0,
        "total_commission": round(total_commission, 2),
        "final_capital": round(final_capital, 2),
    }


def signal_frame_for_confirm(frame: pd.DataFrame, confirm_points: float) -> pd.DataFrame:
    cfg = {
        "sma_length": SMA_LENGTH,
        "sma_source": "close",
        "sma_offset": 0,
        "sma_confirm_points": confirm_points,
        "sma_point_size": POINT_SIZE,
    }
    return app.sma_signal_frame(frame, cfg)


def run_filtered_backtest(
    signal_frame: pd.DataFrame,
    zone: tuple[dt.time, dt.time] | None,
    min_atr: float | None,
    max_atr: float | None,
    tp_points: float,
    sl_points: float,
    trailing_points: float,
    lot_size: float,
) -> dict[str, Any]:
    opens = signal_frame["open"].to_numpy(dtype=float)
    highs = signal_frame["high"].to_numpy(dtype=float)
    lows = signal_frame["low"].to_numpy(dtype=float)
    atrs = signal_frame["atr"].to_numpy(dtype=float)
    times = signal_frame["time"].tolist()
    long_signals = signal_frame["longSignal"].fillna(False).to_numpy(dtype=bool)
    short_signals = signal_frame["shortSignal"].fillna(False).to_numpy(dtype=bool)
    signal_indices = [i for i in range(1, len(signal_frame) - 1) if long_signals[i] or short_signals[i]]
    slippage_points = app.backtest_slippage_points(SLIPPAGE_TICKS)
    commission_per_trade = app.backtest_commission_per_trade(lot_size)
    tp_distance = float(tp_points) * POINT_SIZE
    sl_distance = float(sl_points) * POINT_SIZE
    trail_distance = float(trailing_points) * POINT_SIZE

    capital = STARTING_CAPITAL
    peak = capital
    max_drawdown = 0.0
    total_commission = 0.0
    trades: list[dict[str, Any]] = []
    next_available_index = 1

    for signal_index in signal_indices:
        if signal_index < next_available_index:
            continue
        desired_side = "LONG" if long_signals[signal_index] else "SHORT"
        signal_time = pd.Timestamp(times[signal_index])
        entry_index = signal_index + 1
        entry_time = pd.Timestamp(times[entry_index])
        atr_value = float(atrs[signal_index])
        if not in_zone(entry_time, zone):
            continue
        if not in_atr_band(atr_value, min_atr, max_atr):
            continue
        if desired_side == "LONG":
            entry = opens[entry_index] + slippage_points
            position = {
                "type": "LONG",
                "entry": entry,
                "sl": entry - sl_distance,
                "tp": entry + tp_distance,
                "trail_reference": entry,
                "entry_time": entry_time,
                "entry_signal_time": signal_time,
                "entry_atr": atr_value,
                "entry_zone_hour": entry_time.hour,
            }
        else:
            entry = opens[entry_index] - slippage_points
            position = {
                "type": "SHORT",
                "entry": entry,
                "sl": entry + sl_distance,
                "tp": entry - tp_distance,
                "trail_reference": entry,
                "entry_time": entry_time,
                "entry_signal_time": signal_time,
                "entry_atr": atr_value,
                "entry_zone_hour": entry_time.hour,
            }

        exit_event = None
        exit_index = None
        side = position["type"]
        for i in range(entry_index, len(signal_frame)):
            high = highs[i]
            low = lows[i]
            exit_event = app.realistic_bar_exit(side, high, low, position["sl"], position["tp"], slippage_points)
            if exit_event is not None:
                exit_index = i
                break
            if trail_distance > 0:
                if side == "LONG":
                    position["trail_reference"] = max(position["trail_reference"], high)
                    position["sl"] = max(position["sl"], round(position["trail_reference"] - trail_distance, 2))
                else:
                    position["trail_reference"] = min(position["trail_reference"], low)
                    position["sl"] = min(position["sl"], round(position["trail_reference"] + trail_distance, 2))
        if exit_event is None or exit_index is None:
            break

        exit_price = float(exit_event["exit_price"])
        raw_pnl = exit_price - position["entry"] if side == "LONG" else position["entry"] - exit_price
        gross_pnl = raw_pnl * lot_size
        commission = app.backtest_trade_cost(position["entry"], exit_price, lot_size, commission_per_trade)
        pnl = gross_pnl - commission
        total_commission += commission
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        trades.append(
            {
                "entry_time": position["entry_time"].isoformat(),
                "exit_time": pd.Timestamp(times[exit_index]).isoformat(),
                "type": side,
                "entry_atr": round(float(position["entry_atr"]), 4),
                "entry_hour": int(position["entry_zone_hour"]),
                "entry_price": round(float(position["entry"]), 2),
                "exit_price": round(exit_price, 2),
                "exit_reason": str(exit_event["exit_reason"]),
                "gross_pnl": round(gross_pnl, 2),
                "commission": round(commission, 2),
                "pnl": round(pnl, 2),
                "capital": round(capital, 2),
            }
        )
        next_available_index = exit_index + 1
        if capital <= 0:
            break

    summary = compute_stats(trades, capital, max_drawdown, total_commission)
    return {"summary": summary, "trades": trades}


def build_potential_trades(
    signal_frame: pd.DataFrame,
    tp_points: float,
    sl_points: float,
    trailing_points: float,
    lot_size: float,
) -> list[dict[str, Any]]:
    opens = signal_frame["open"].to_numpy(dtype=float)
    highs = signal_frame["high"].to_numpy(dtype=float)
    lows = signal_frame["low"].to_numpy(dtype=float)
    atrs = signal_frame["atr"].to_numpy(dtype=float)
    times = signal_frame["time"].tolist()
    long_signals = signal_frame["longSignal"].fillna(False).to_numpy(dtype=bool)
    short_signals = signal_frame["shortSignal"].fillna(False).to_numpy(dtype=bool)
    signal_indices = [i for i in range(1, len(signal_frame) - 1) if long_signals[i] or short_signals[i]]

    slippage_points = app.backtest_slippage_points(SLIPPAGE_TICKS)
    commission_per_trade = app.backtest_commission_per_trade(lot_size)
    tp_distance = float(tp_points) * POINT_SIZE
    sl_distance = float(sl_points) * POINT_SIZE
    trail_distance = float(trailing_points) * POINT_SIZE
    potentials: list[dict[str, Any]] = []

    for signal_index in signal_indices:
        side = "LONG" if long_signals[signal_index] else "SHORT"
        entry_index = signal_index + 1
        entry_time = pd.Timestamp(times[entry_index])
        if side == "LONG":
            entry = opens[entry_index] + slippage_points
            position = {
                "sl": entry - sl_distance,
                "tp": entry + tp_distance,
                "trail_reference": entry,
            }
        else:
            entry = opens[entry_index] - slippage_points
            position = {
                "sl": entry + sl_distance,
                "tp": entry - tp_distance,
                "trail_reference": entry,
            }
        exit_event = None
        exit_index = None
        for i in range(entry_index, len(signal_frame)):
            high = highs[i]
            low = lows[i]
            exit_event = app.realistic_bar_exit(side, high, low, position["sl"], position["tp"], slippage_points)
            if exit_event is not None:
                exit_index = i
                break
            if trail_distance > 0:
                if side == "LONG":
                    position["trail_reference"] = max(position["trail_reference"], high)
                    position["sl"] = max(position["sl"], round(position["trail_reference"] - trail_distance, 2))
                else:
                    position["trail_reference"] = min(position["trail_reference"], low)
                    position["sl"] = min(position["sl"], round(position["trail_reference"] + trail_distance, 2))
        if exit_event is None or exit_index is None:
            continue
        exit_price = float(exit_event["exit_price"])
        raw_pnl = exit_price - entry if side == "LONG" else entry - exit_price
        gross_pnl = raw_pnl * lot_size
        commission = app.backtest_trade_cost(entry, exit_price, lot_size, commission_per_trade)
        potentials.append(
            {
                "signal_index": signal_index,
                "entry_index": entry_index,
                "exit_index": exit_index,
                "entry_time": entry_time,
                "exit_time": pd.Timestamp(times[exit_index]),
                "type": side,
                "entry_atr": float(atrs[signal_index]),
                "entry_hour": int(entry_time.hour),
                "entry_price": round(float(entry), 2),
                "exit_price": round(exit_price, 2),
                "exit_reason": str(exit_event["exit_reason"]),
                "gross_pnl": round(gross_pnl, 2),
                "commission": round(commission, 2),
                "pnl": round(gross_pnl - commission, 2),
            }
        )
    return potentials


def evaluate_potential_trades(
    potentials: list[dict[str, Any]],
    zone: tuple[dt.time, dt.time] | None,
    min_atr: float | None,
    max_atr: float | None,
) -> dict[str, Any]:
    capital = STARTING_CAPITAL
    peak = capital
    max_drawdown = 0.0
    next_available_index = 1
    total_commission = 0.0
    trades: list[dict[str, Any]] = []
    for candidate in potentials:
        if int(candidate["signal_index"]) < next_available_index:
            continue
        if not in_zone(candidate["entry_time"], zone):
            continue
        if not in_atr_band(float(candidate["entry_atr"]), min_atr, max_atr):
            continue
        pnl = float(candidate["pnl"])
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        total_commission += float(candidate["commission"])
        trades.append(
            {
                "entry_time": candidate["entry_time"].isoformat(),
                "exit_time": candidate["exit_time"].isoformat(),
                "type": candidate["type"],
                "entry_atr": round(float(candidate["entry_atr"]), 4),
                "entry_hour": candidate["entry_hour"],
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
        if capital <= 0:
            break
    summary = compute_stats(trades, capital, max_drawdown, total_commission)
    return {"summary": summary, "trades": trades}


def summarize_group(trades: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    grouped: dict[Any, list[dict[str, Any]]] = {}
    for trade in trades:
        grouped.setdefault(trade.get(key), []).append(trade)
    rows = []
    for value, items in grouped.items():
        pnl = sum(float(t["pnl"]) for t in items)
        wins = sum(1 for t in items if float(t["pnl"]) > 0)
        rows.append(
            {
                key: value,
                "trades": len(items),
                "wins": wins,
                "losses": len(items) - wins,
                "win_rate": round(wins / len(items) * 100.0, 2) if items else 0.0,
                "net_pnl": round(pnl, 2),
                "expectancy": round(pnl / len(items), 2) if items else 0.0,
            }
        )
    return sorted(rows, key=lambda r: r["net_pnl"], reverse=True)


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
    app.load_config()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    frame = load_frame()
    lot_size = app.backtest_lot_size()
    signal_frames = {confirm: signal_frame_for_confirm(frame, confirm) for confirm in CONFIRM_POINTS}

    results: list[dict[str, Any]] = []
    best_trades: list[dict[str, Any]] = []
    best_key: tuple[Any, ...] | None = None
    total = len(ZONES) * len(ATR_BANDS) * len(CONFIRM_POINTS) * len(TP_POINTS) * len(SL_POINTS) * len(TRAILING_POINTS)
    completed = 0
    potential_cache: dict[tuple[float, float, float, float], list[dict[str, Any]]] = {}
    for confirm, tp, sl, trail in itertools.product(CONFIRM_POINTS, TP_POINTS, SL_POINTS, TRAILING_POINTS):
        potentials = build_potential_trades(signal_frames[confirm], tp, sl, trail, lot_size)
        potential_cache[(confirm, tp, sl, trail)] = potentials
        for zone_name, zone in ZONES.items():
            for atr_name, min_atr, max_atr in ATR_BANDS:
                completed += 1
                result = evaluate_potential_trades(potentials, zone, min_atr, max_atr)
                summary = result["summary"]
                row = {
                    "zone": zone_name,
                    "atr_band": atr_name,
                    "min_atr": "" if min_atr is None else min_atr,
                    "max_atr": "" if max_atr is None else max_atr,
                    "sma_length": SMA_LENGTH,
                    "confirm_points": confirm,
                    "tp_points": tp,
                    "sl_points": sl,
                    "trailing_points": trail,
                    **summary,
                }
                results.append(row)
                key = (row["net_pnl"], row["profit_factor"], row["trades"], -row["max_drawdown"])
                if best_key is None or key > best_key:
                    best_key = key
                    best_trades = result["trades"]
                if completed % 5000 == 0:
                    print(f"Completed {completed}/{total}")

    results_sorted = sorted(results, key=lambda r: (r["net_pnl"], r["profit_factor"], r["trades"]), reverse=True)
    robust_sorted = sorted(
        [r for r in results if int(r["trades"]) >= 20],
        key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"]),
        reverse=True,
    )
    best = results_sorted[0]
    best_robust = robust_sorted[0] if robust_sorted else best

    zone_summary = []
    for zone_name in ZONES:
        subset = [r for r in results if r["zone"] == zone_name]
        best_row = max(subset, key=lambda r: (r["net_pnl"], r["profit_factor"], r["trades"]))
        robust_subset = [r for r in subset if int(r["trades"]) >= 20]
        robust_row = max(robust_subset, key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"])) if robust_subset else best_row
        zone_summary.append(
            {
                "zone": zone_name,
                "best_net_pnl": best_row["net_pnl"],
                "best_trades": best_row["trades"],
                "best_atr_band": best_row["atr_band"],
                "best_params": f"C{best_row['confirm_points']} TP{best_row['tp_points']} SL{best_row['sl_points']} TR{best_row['trailing_points']}",
                "robust_net_pnl": robust_row["net_pnl"],
                "robust_trades": robust_row["trades"],
                "robust_atr_band": robust_row["atr_band"],
                "robust_params": f"C{robust_row['confirm_points']} TP{robust_row['tp_points']} SL{robust_row['sl_points']} TR{robust_row['trailing_points']}",
            }
        )
    zone_summary = sorted(zone_summary, key=lambda r: r["robust_net_pnl"], reverse=True)

    atr_summary = []
    for atr_name, _, _ in ATR_BANDS:
        subset = [r for r in results if r["atr_band"] == atr_name]
        best_row = max(subset, key=lambda r: (r["net_pnl"], r["profit_factor"], r["trades"]))
        robust_subset = [r for r in subset if int(r["trades"]) >= 20]
        robust_row = max(robust_subset, key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"])) if robust_subset else best_row
        atr_summary.append(
            {
                "atr_band": atr_name,
                "best_net_pnl": best_row["net_pnl"],
                "best_zone": best_row["zone"],
                "best_trades": best_row["trades"],
                "best_params": f"C{best_row['confirm_points']} TP{best_row['tp_points']} SL{best_row['sl_points']} TR{best_row['trailing_points']}",
                "robust_net_pnl": robust_row["net_pnl"],
                "robust_zone": robust_row["zone"],
                "robust_trades": robust_row["trades"],
                "robust_params": f"C{robust_row['confirm_points']} TP{robust_row['tp_points']} SL{robust_row['sl_points']} TR{robust_row['trailing_points']}",
            }
        )
    atr_summary = sorted(atr_summary, key=lambda r: r["robust_net_pnl"], reverse=True)

    best_hour_summary = summarize_group(best_trades, "entry_hour")
    best_side_summary = summarize_group(best_trades, "type")

    write_csv(OUT_DIR / "all_combinations.csv", results_sorted)
    write_csv(OUT_DIR / "top_robust_combinations.csv", robust_sorted[:200])
    write_csv(OUT_DIR / "zone_summary.csv", zone_summary)
    write_csv(OUT_DIR / "atr_band_summary.csv", atr_summary)
    write_csv(OUT_DIR / "best_trades.csv", best_trades)
    write_csv(OUT_DIR / "best_hour_summary.csv", best_hour_summary)
    write_csv(OUT_DIR / "best_side_summary.csv", best_side_summary)

    report = f"""# SMA{SMA_LENGTH} M1 Zone and ATR Research

Generated: {dt.datetime.now().isoformat(timespec='seconds')}

## Dataset

- Source: `{app.candle_csv_path('BTCUSD', 'M1')}`
- Candle rows: {len(frame)}
- Date range: {frame['time'].iloc[0]} to {frame['time'].iloc[-1]} IST
- Strategy: SMA{SMA_LENGTH} close source, M1 candles, next-open entry after confirmation candle.
- Lot size: {lot_size}
- Starting capital: {STARTING_CAPITAL}
- Commission model: {app.backtest_commission_per_trade(lot_size)} per completed trade.
- Slippage ticks: {SLIPPAGE_TICKS}

## Sweep

- Zones: {', '.join(ZONES.keys())}
- ATR bands: {', '.join(name for name, _, _ in ATR_BANDS)}
- Confirm points: {CONFIRM_POINTS}
- TP points: {TP_POINTS}
- SL points: {SL_POINTS}
- Trailing points: {TRAILING_POINTS}
- Total combinations: {len(results)}

## Best Overall Combination

{json.dumps(best, indent=2)}

## Best Robust Combination (Minimum 20 Trades)

{json.dumps(best_robust, indent=2)}

## Top Robust Combinations

{markdown_table(robust_sorted, ['zone','atr_band','confirm_points','tp_points','sl_points','trailing_points','trades','win_rate','net_pnl','max_drawdown','profit_factor','expectancy'], 20)}

## Zone Summary

{markdown_table(zone_summary, ['zone','robust_net_pnl','robust_trades','robust_atr_band','robust_params','best_net_pnl','best_trades','best_atr_band','best_params'], 10)}

## ATR Band Summary

{markdown_table(atr_summary, ['atr_band','robust_net_pnl','robust_zone','robust_trades','robust_params','best_net_pnl','best_zone','best_trades','best_params'], 10)}

## Best Combination Profit by Entry Hour

{markdown_table(best_hour_summary, ['entry_hour','trades','wins','losses','win_rate','net_pnl','expectancy'], 24)}

## Best Combination Profit by Side

{markdown_table(best_side_summary, ['type','trades','wins','losses','win_rate','net_pnl','expectancy'], 5)}

## Output Files

- `all_combinations.csv`
- `top_robust_combinations.csv`
- `zone_summary.csv`
- `atr_band_summary.csv`
- `best_trades.csv`
- `best_hour_summary.csv`
- `best_side_summary.csv`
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
                "out_dir": str(OUT_DIR),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(json.dumps({"out_dir": str(OUT_DIR), "best": best, "best_robust": best_robust}, indent=2))


if __name__ == "__main__":
    main()
