from __future__ import annotations

import argparse
import csv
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

import kattyy_strategy  # noqa: E402


DATA_PATH = ROOT / "data" / "candles" / "BTCUSD_M1.csv"
CONFIG_PATH = ROOT / "data" / "config.json"
OLD_SUMMARY_PATH = ROOT / "data" / "backtests" / "kattyy_grid_summary.json"
OUT_DIR = ROOT / "data" / "backtests"


def load_candles() -> pd.DataFrame:
    frame = pd.read_csv(DATA_PATH)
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
    frame.loc[regular_rows, "time"] = frame.loc[regular_rows, "date"].astype(str) + " " + frame.loc[regular_rows, "time"].astype(str)
    frame["time"] = pd.to_datetime(frame["time"], format="mixed")
    for col in ("open", "high", "low", "close"):
        frame[col] = frame[col].astype(float)
    return frame.dropna(subset=["time", "open", "high", "low", "close"]).sort_values("time").reset_index(drop=True)


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def normalize_params(params: dict[str, Any]) -> dict[str, Any]:
    return {
        "lookback": int(params.get("lookback", params.get("kattyy_lookback_period", 6))),
        "rr": float(params.get("rr", params.get("kattyy_rr_ratio", 1.5))),
        "trend_filter": bool(params.get("trend_filter", params.get("kattyy_use_trend_filter", True))),
        "trend_period": int(params.get("trend_period", params.get("kattyy_trend_period", 200))),
        "buffer_pct": float(params.get("buffer_pct", params.get("kattyy_breakout_buffer_pct", 0.0))),
        "atr_mult": float(params.get("atr_mult", params.get("kattyy_breakout_atr_multiplier", 0.0))),
        "aggressive": bool(params.get("aggressive", params.get("kattyy_aggressive_mode", False))),
    }


def strategy_candidates(cfg: dict[str, Any], full_strategy_grid: bool) -> list[dict[str, Any]]:
    if full_strategy_grid:
        return [
            normalize_params(
                {
                    "lookback": lookback,
                    "rr": rr,
                    "trend_filter": trend_filter,
                    "trend_period": trend_period,
                    "buffer_pct": buffer_pct,
                    "atr_mult": atr_mult,
                    "aggressive": aggressive,
                }
            )
            for lookback, rr, trend_filter, trend_period, buffer_pct, atr_mult, aggressive in itertools.product(
                [4, 6, 8, 10, 12],
                [1.0, 1.5, 2.0, 3.0],
                [False, True],
                [50, 100, 200],
                [0.0, 0.02, 0.05],
                [0.0, 0.25, 1.0],
                [False, True],
            )
        ]

    candidates: list[dict[str, Any]] = [
        normalize_params(
            {
                "kattyy_lookback_period": cfg.get("kattyy_lookback_period", 6),
                "kattyy_rr_ratio": cfg.get("kattyy_rr_ratio", 1.5),
                "kattyy_use_trend_filter": cfg.get("kattyy_use_trend_filter", True),
                "kattyy_trend_period": cfg.get("kattyy_trend_period", 200),
                "kattyy_breakout_buffer_pct": cfg.get("kattyy_breakout_buffer_pct", 0.0),
                "kattyy_breakout_atr_multiplier": cfg.get("kattyy_breakout_atr_multiplier", 0.0),
                "kattyy_aggressive_mode": cfg.get("kattyy_aggressive_mode", False),
            }
        )
    ]
    if OLD_SUMMARY_PATH.exists():
        old = json.loads(OLD_SUMMARY_PATH.read_text(encoding="utf-8"))
        for key in ("best_profit_top_10", "best_balanced_top_10", "safer_top_10"):
            for row in old.get(key, []):
                if "params" in row:
                    candidates.append(normalize_params(row["params"]))

    seen: set[tuple[Any, ...]] = set()
    unique: list[dict[str, Any]] = []
    for params in candidates:
        marker = tuple(params.items())
        if marker not in seen:
            unique.append(params)
            seen.add(marker)
    return unique


def exit_variants() -> list[dict[str, Any]]:
    variants = [{"exit_mode": "fixed_only", "trail_step": 0.0, "trail_mult": 0.0, "be_trigger": 0.0, "be_offset": 0.0}]

    for trigger, offset in itertools.product([50.0, 100.0, 114.0, 150.0, 200.0], [0.0, 10.0, 25.0, 50.0]):
        variants.append(
            {
                "exit_mode": "breakeven_only",
                "trail_step": 0.0,
                "trail_mult": 0.0,
                "be_trigger": trigger,
                "be_offset": offset,
            }
        )

    for step, mult in itertools.product([25.0, 50.0, 100.0, 150.0, 200.0], [1.0, 2.5, 5.0, 10.0, 30.0]):
        variants.append(
            {
                "exit_mode": "trailing_only",
                "trail_step": step,
                "trail_mult": mult,
                "be_trigger": 0.0,
                "be_offset": 0.0,
            }
        )

    for trigger, offset, step, mult in itertools.product(
        [50.0, 100.0, 114.0, 150.0],
        [0.0, 10.0, 25.0],
        [50.0, 100.0, 150.0],
        [1.0, 2.5, 5.0, 10.0, 30.0],
    ):
        variants.append(
            {
                "exit_mode": "trailing_plus_breakeven",
                "trail_step": step,
                "trail_mult": mult,
                "be_trigger": trigger,
                "be_offset": offset,
            }
        )
    return variants


def quick_exit_variants() -> list[dict[str, Any]]:
    variants = [{"exit_mode": "fixed_only", "trail_step": 0.0, "trail_mult": 0.0, "be_trigger": 0.0, "be_offset": 0.0}]
    for trigger, offset in itertools.product([100.0, 114.0, 150.0], [0.0, 10.0, 25.0]):
        variants.append(
            {
                "exit_mode": "breakeven_only",
                "trail_step": 0.0,
                "trail_mult": 0.0,
                "be_trigger": trigger,
                "be_offset": offset,
            }
        )
    for step, mult in itertools.product([50.0, 100.0, 150.0], [1.0, 2.5, 5.0, 10.0, 30.0]):
        variants.append(
            {
                "exit_mode": "trailing_only",
                "trail_step": step,
                "trail_mult": mult,
                "be_trigger": 0.0,
                "be_offset": 0.0,
            }
        )
    for trigger, offset, step, mult in itertools.product(
        [100.0, 114.0, 150.0],
        [0.0, 10.0],
        [50.0, 100.0, 150.0],
        [2.5, 10.0, 30.0],
    ):
        variants.append(
            {
                "exit_mode": "trailing_plus_breakeven",
                "trail_step": step,
                "trail_mult": mult,
                "be_trigger": trigger,
                "be_offset": offset,
            }
        )
    return variants


def signal_frame(df: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    frame = kattyy_strategy._build_breakout_frame(
        df,
        params["lookback"],
        params["trend_period"],
        params["buffer_pct"] / 100.0,
        params["atr_mult"],
    )
    if params["trend_filter"]:
        frame["longSignal"] = frame["longSignal"] & ((frame["close"] >= frame["EMA"]) | frame["trend_rising"])
        frame["shortSignal"] = frame["shortSignal"] & ((frame["close"] <= frame["EMA"]) | frame["trend_falling"])
    if params["aggressive"]:
        momentum_long = (frame["close"] > frame["EMA"]) & (frame["close"] > frame["prev_close"])
        momentum_short = (frame["close"] < frame["EMA"]) & (frame["close"] < frame["prev_close"])
        if params["trend_filter"]:
            momentum_long = momentum_long & frame["trend_rising"]
            momentum_short = momentum_short & frame["trend_falling"]
        frame["longSignal"] = frame["longSignal"] | momentum_long
        frame["shortSignal"] = frame["shortSignal"] | momentum_short
    return frame


def profit_factor(gross_profit: float, gross_loss: float) -> float:
    if gross_loss == 0:
        return round(gross_profit, 2) if gross_profit else 0.0
    return round(gross_profit / abs(gross_loss), 2)


def run_one(
    frame: pd.DataFrame,
    params: dict[str, Any],
    exit_cfg: dict[str, Any],
    lot_size: float,
    starting_capital: float,
) -> dict[str, Any]:
    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)
    closes = frame["close"].to_numpy(dtype=float)
    long_signals = frame["longSignal"].to_numpy(dtype=bool)
    short_signals = frame["shortSignal"].to_numpy(dtype=bool)
    capital = starting_capital
    peak = starting_capital
    max_drawdown = 0.0
    position: dict[str, Any] | None = None
    wins = 0
    losses = 0
    gross_profit = 0.0
    gross_loss = 0.0
    trades = 0

    trail_distance = float(exit_cfg["trail_step"]) * float(exit_cfg["trail_mult"]) * 0.01
    be_trigger = float(exit_cfg["be_trigger"])
    be_offset = float(exit_cfg["be_offset"])

    for i in range(1, len(closes)):
        high = highs[i]
        low = lows[i]

        if position is None:
            if long_signals[i]:
                entry = closes[i]
                sl = lows[i - 1]
                risk = entry - sl
                if risk > 0 and math.isfinite(risk):
                    position = {
                        "type": "LONG",
                        "entry": entry,
                        "sl": sl,
                        "tp": entry + risk * params["rr"],
                        "trail_reference": entry,
                    }
            elif short_signals[i]:
                entry = closes[i]
                sl = highs[i - 1]
                risk = sl - entry
                if risk > 0 and math.isfinite(risk):
                    position = {
                        "type": "SHORT",
                        "entry": entry,
                        "sl": sl,
                        "tp": entry - risk * params["rr"],
                        "trail_reference": entry,
                    }
            continue

        side = position["type"]
        if side == "LONG":
            # Conservative ordering when high and low both cross exits in one candle.
            exit_price = None
            result = ""
            if low <= position["sl"]:
                exit_price = position["sl"]
                result = "SL"
            elif high >= position["tp"]:
                exit_price = position["tp"]
                result = "TP"
            if exit_price is None:
                if be_trigger > 0 and high - position["entry"] >= be_trigger:
                    position["sl"] = max(position["sl"], round(position["entry"] + be_offset, 2))
                if trail_distance > 0:
                    position["trail_reference"] = max(position["trail_reference"], high)
                    position["sl"] = max(position["sl"], round(position["trail_reference"] - trail_distance, 2))
                continue
            raw_pnl = exit_price - position["entry"]
        else:
            exit_price = None
            result = ""
            if high >= position["sl"]:
                exit_price = position["sl"]
                result = "SL"
            elif low <= position["tp"]:
                exit_price = position["tp"]
                result = "TP"
            if exit_price is None:
                if be_trigger > 0 and position["entry"] - low >= be_trigger:
                    position["sl"] = min(position["sl"], round(position["entry"] - be_offset, 2))
                if trail_distance > 0:
                    position["trail_reference"] = min(position["trail_reference"], low)
                    position["sl"] = min(position["sl"], round(position["trail_reference"] + trail_distance, 2))
                continue
            raw_pnl = position["entry"] - exit_price

        pnl = raw_pnl * lot_size
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        trades += 1
        if pnl > 0:
            wins += 1
            gross_profit += pnl
        else:
            losses += 1
            gross_loss += pnl
        position = None
        if capital <= 0:
            break

    net_pnl = capital - starting_capital
    return {
        **params,
        **exit_cfg,
        "trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate": round((wins / trades * 100.0) if trades else 0.0, 2),
        "net_pnl": round(net_pnl, 2),
        "final_capital": round(capital, 2),
        "max_drawdown": round(max_drawdown, 2),
        "return_pct": round(net_pnl / starting_capital * 100.0, 2) if starting_capital else 0.0,
        "max_drawdown_pct": round(max_drawdown / starting_capital * 100.0, 2) if starting_capital else 0.0,
        "profit_factor": profit_factor(gross_profit, gross_loss),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--starting-capital", type=float, default=1000.0)
    parser.add_argument("--full-strategy-grid", action="store_true")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--max-strategies", type=int, default=0)
    args = parser.parse_args()

    started = time.time()
    cfg = load_config()
    candles = load_candles()
    lot_size = float(cfg.get("volume_btc", cfg.get("volume", 0.2)) or 0.2)
    strategy_grid = strategy_candidates(cfg, args.full_strategy_grid)
    if args.max_strategies > 0:
        strategy_grid = strategy_grid[: args.max_strategies]
    exits = quick_exit_variants() if args.quick else exit_variants()

    rows: list[dict[str, Any]] = []
    for idx, params in enumerate(strategy_grid, start=1):
        prepared = signal_frame(candles, params)
        for exit_cfg in exits:
            rows.append(run_one(prepared, params, exit_cfg, lot_size, args.starting_capital))
        print(f"{idx}/{len(strategy_grid)} strategy candidates complete", flush=True)

    rows.sort(key=lambda row: (row["net_pnl"], -row["max_drawdown"], row["profit_factor"]), reverse=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = OUT_DIR / "kattyy_exit_sweep_results.csv"
    summary_path = OUT_DIR / "kattyy_exit_sweep_summary.json"

    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    by_mode: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_mode.setdefault(row["exit_mode"], []).append(row)

    summary = {
        "meta": {
            "data_rows": len(candles),
            "data_from": candles["time"].iloc[0].isoformat(),
            "data_to": candles["time"].iloc[-1].isoformat(),
            "starting_capital": args.starting_capital,
            "lot_size": lot_size,
            "strategy_candidates": len(strategy_grid),
            "exit_variants": len(exits),
            "combinations": len(rows),
            "seconds": round(time.time() - started, 2),
            "result_csv": str(csv_path.relative_to(ROOT)),
        },
        "best_overall_top_10": rows[:10],
        "best_by_exit_mode": {mode: mode_rows[:5] for mode, mode_rows in sorted(by_mode.items())},
    }
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary["meta"], indent=2))
    print(json.dumps(summary["best_overall_top_10"][:3], indent=2))


if __name__ == "__main__":
    main()
