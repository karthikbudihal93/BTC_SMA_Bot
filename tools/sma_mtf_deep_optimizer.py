from __future__ import annotations

import csv
import datetime as dt
import itertools
import json
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import MetaTrader5 as mt5
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app  # noqa: E402


IST = ZoneInfo("Asia/Kolkata")
STARTING_CAPITAL = 1000.0
OUT_DIR = ROOT / "data" / "backtests" / "sma_mtf_deep_optimizer"
TIMEFRAMES = {"M1": mt5.TIMEFRAME_M1, "M2": mt5.TIMEFRAME_M2, "M3": mt5.TIMEFRAME_M3}
COOLDOWNS = list(range(0, 181, 5))


def parse_hhmm(value: Any, default: str = "00:00") -> int:
    parts = str(value or default).split(":", 1)
    return int(parts[0]) % 24 * 60 + int(parts[1][:2]) % 60


def in_window(current: int, start: int, end: int) -> bool:
    return start <= current <= end if start <= end else current >= start or current <= end


def session_allowed(ts: pd.Timestamp, cfg: dict[str, Any]) -> bool:
    if not bool(cfg.get("sma_session_filter_enabled", True)):
        return True
    local = pd.Timestamp(ts).tz_convert(IST)
    current = local.hour * 60 + local.minute
    windows = (
        (cfg.get("sma_asian_session_start"), cfg.get("sma_asian_session_end")),
        (cfg.get("sma_london_session_start"), cfg.get("sma_london_session_end")),
        (cfg.get("sma_new_york_session_start"), cfg.get("sma_new_york_session_end")),
    )
    return any(in_window(current, parse_hhmm(start), parse_hhmm(end)) for start, end in windows)


def fetch_rates(tf_name: str, start: dt.datetime, end: dt.datetime) -> pd.DataFrame:
    frames: list[pd.DataFrame] = []
    cursor = start
    while cursor < end:
        nxt = min(cursor + dt.timedelta(days=31), end)
        rates = mt5.copy_rates_range(
            "BTCUSD",
            TIMEFRAMES[tf_name],
            cursor.astimezone(dt.timezone.utc),
            nxt.astimezone(dt.timezone.utc),
        )
        if rates is not None and len(rates) > 0:
            frames.append(pd.DataFrame(rates))
        cursor = nxt
    if not frames:
        raise RuntimeError(f"No MT5 rates returned for {tf_name}: {mt5.last_error()}")
    frame = pd.concat(frames, ignore_index=True).drop_duplicates("time").sort_values("time")
    frame["time"] = pd.to_datetime(frame["time"], unit="s", utc=True).dt.tz_convert(IST)
    frame["volume"] = pd.to_numeric(frame.get("tick_volume", 0), errors="coerce").fillna(0)
    return frame[["time", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


def profit_factor(gross_profit: float, gross_loss: float) -> float:
    if gross_loss == 0:
        return round(gross_profit, 2) if gross_profit else 0.0
    return round(gross_profit / abs(gross_loss), 2)


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    pnls = [float(t["pnl"]) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    capital = STARTING_CAPITAL
    peak = capital
    max_drawdown = 0.0
    for pnl in pnls:
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
    gross_profit = sum(wins)
    gross_loss = sum(losses)
    months = sorted({str(t["entry_time"])[:7] for t in trades})
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / len(trades) * 100.0, 2) if trades else 0.0,
        "net_pnl": round(sum(pnls), 2),
        "final_capital": round(capital, 2),
        "max_drawdown": round(max_drawdown, 2),
        "profit_factor": profit_factor(gross_profit, gross_loss),
        "expectancy": round(sum(pnls) / len(trades), 2) if trades else 0.0,
        "sl_count": sum(t["exit_reason"] == "SL" for t in trades),
        "tp_count": sum(t["exit_reason"] == "TP" for t in trades),
        "loss_sl_count": sum(t["exit_reason"] == "SL" and float(t["pnl"]) < 0 for t in trades),
        "profit_sl_count": sum(t["exit_reason"] == "SL" and float(t["pnl"]) >= 0 for t in trades),
        "sl_after_50pt_mfe": sum(t["exit_reason"] == "SL" and float(t.get("mfe_points", 0)) >= 50 for t in trades),
        "months": len(months),
    }


def monthly_rows(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for month in sorted({str(t["entry_time"])[:7] for t in trades}):
        group = [t for t in trades if str(t["entry_time"]).startswith(month)]
        rows.append({"month": month, **summarize(group)})
    return rows


def build_potentials(
    signal_frame: pd.DataFrame,
    cfg: dict[str, Any],
    tf_name: str,
    start: dt.datetime,
    end: dt.datetime,
    lot_size: float,
    commission_per_trade: float,
) -> list[dict[str, Any]]:
    opens = signal_frame["open"].to_numpy(dtype=float)
    highs = signal_frame["high"].to_numpy(dtype=float)
    lows = signal_frame["low"].to_numpy(dtype=float)
    times = signal_frame["time"].tolist()
    long_signals = signal_frame["longSignal"].fillna(False).to_numpy(dtype=bool)
    short_signals = signal_frame["shortSignal"].fillna(False).to_numpy(dtype=bool)
    tp_distance = float(cfg["sma_tp_points"])
    sl_distance = float(cfg["sma_sl_points"])
    trail_distance = float(cfg.get("sma_trailing_points", 0) or 0)
    potentials: list[dict[str, Any]] = []

    signal_indices = np.flatnonzero(long_signals | short_signals)
    for signal_index in signal_indices:
        entry_index = int(signal_index) + 1
        if entry_index >= len(signal_frame):
            continue
        signal_time = pd.Timestamp(times[int(signal_index)])
        entry_time = pd.Timestamp(times[entry_index])
        if entry_time < start or entry_time >= end or not session_allowed(signal_time, cfg):
            continue
        side = "LONG" if long_signals[int(signal_index)] else "SHORT"
        entry = float(opens[entry_index])
        if side == "LONG":
            stop_loss = entry - sl_distance
            take_profit = entry + tp_distance
        else:
            stop_loss = entry + sl_distance
            take_profit = entry - tp_distance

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
        hit_positions = np.flatnonzero(stop_hits | target_hits)
        if len(hit_positions) == 0:
            continue
        hit_pos = int(hit_positions[0])
        exit_index = entry_index + hit_pos
        if bool(stop_hits[hit_pos]):
            exit_reason = "SL"
            exit_price = float(stop_levels[hit_pos])
        else:
            exit_reason = "TP"
            exit_price = float(take_profit)
        raw_pnl = exit_price - entry if side == "LONG" else entry - exit_price
        gross_pnl = raw_pnl * lot_size
        commission = app.backtest_trade_cost(entry, exit_price, lot_size, commission_per_trade)
        mfe = (
            max(0.0, float(np.max(high_slice[: hit_pos + 1])) - entry)
            if side == "LONG"
            else max(0.0, entry - float(np.min(low_slice[: hit_pos + 1])))
        )
        mae = (
            max(0.0, entry - float(np.min(low_slice[: hit_pos + 1])))
            if side == "LONG"
            else max(0.0, float(np.max(high_slice[: hit_pos + 1])) - entry)
        )
        potentials.append(
            {
                "timeframe": tf_name,
                "signal_index": int(signal_index),
                "entry_index": entry_index,
                "exit_index": exit_index,
                "signal_time": signal_time,
                "entry_time": entry_time,
                "exit_time": pd.Timestamp(times[exit_index]),
                "type": side,
                "entry_price": round(entry, 2),
                "exit_price": round(exit_price, 2),
                "exit_reason": exit_reason,
                "mfe_points": round(mfe, 2),
                "mae_points": round(mae, 2),
                "gross_pnl": round(gross_pnl, 2),
                "commission": round(commission, 2),
                "pnl": round(gross_pnl - commission, 2),
            }
        )
    return potentials


def evaluate_potentials(potentials: list[dict[str, Any]], cooldown_minutes: int) -> list[dict[str, Any]]:
    next_available_index = 1
    cooldown_until: pd.Timestamp | None = None
    cooldown_delta = pd.Timedelta(minutes=float(cooldown_minutes))
    trades: list[dict[str, Any]] = []
    for candidate in potentials:
        if int(candidate["signal_index"]) < next_available_index:
            continue
        entry_time = candidate["entry_time"]
        if cooldown_until is not None and entry_time < cooldown_until:
            continue
        trade = {
            **candidate,
            "entry_time": candidate["entry_time"].isoformat(),
            "signal_time": candidate["signal_time"].isoformat(),
            "exit_time": candidate["exit_time"].isoformat(),
        }
        trades.append(trade)
        next_available_index = int(candidate["exit_index"]) + 1
        if candidate["exit_reason"] == "SL" and float(candidate["pnl"]) < 0 and cooldown_minutes > 0:
            cooldown_until = candidate["exit_time"] + cooldown_delta
    return trades


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text("", encoding="utf-8")
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def parameter_sets() -> list[dict[str, int]]:
    coarse = [
        {"confirm": c, "tp": tp, "sl": sl, "trail": tr}
        for c, tp, sl, tr in itertools.product(
            [50, 75, 100, 150],
            [400, 600, 800, 1000],
            [150, 200, 250, 300],
            [0, 200, 250, 300],
        )
    ]
    focused = [
        {"confirm": c, "tp": tp, "sl": sl, "trail": tr}
        for c, tp, sl, tr in itertools.product(
            [40, 50, 60, 75, 100],
            [500, 600, 700, 800],
            [175, 200, 225, 250],
            [0, 225, 250, 275],
        )
    ]
    unique = {}
    for row in [*coarse, *focused]:
        unique[(row["confirm"], row["tp"], row["sl"], row["trail"])] = row
    return list(unique.values())


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    app.load_config()
    ok, err = app.mt5_connect()
    if not ok:
        raise RuntimeError(err)
    now = dt.datetime.now(IST)
    start = now - dt.timedelta(days=92)
    fetch_start = start - dt.timedelta(days=3)
    base_cfg = dict(app.config)
    base_cfg.update({"sma_length": 75, "sma_source": "close", "sma_offset": 0, "sma_point_size": 1.0})
    lot_size = app.backtest_lot_size()
    commission_per_trade = app.backtest_commission_per_trade(lot_size)

    frames = {tf: fetch_rates(tf, fetch_start, now) for tf in TIMEFRAMES}
    params = parameter_sets()
    signal_cache: dict[tuple[str, int], pd.DataFrame] = {}
    all_rows: list[dict[str, Any]] = []
    best_trades: list[dict[str, Any]] = []
    best_row: dict[str, Any] | None = None

    for tf_name, frame in frames.items():
        for idx, params_row in enumerate(params, start=1):
            cfg = dict(base_cfg)
            cfg.update(
                {
                    "sma_timeframe": tf_name,
                    "candle_timeframe": tf_name,
                    "sma_confirm_points": params_row["confirm"],
                    "sma_tp_points": params_row["tp"],
                    "sma_sl_points": params_row["sl"],
                    "sma_trailing_points": params_row["trail"],
                }
            )
            signal_key = (tf_name, params_row["confirm"])
            if signal_key not in signal_cache:
                signal_cache[signal_key] = app.sma_signal_frame(frame, cfg).reset_index(drop=True)
            potentials = build_potentials(signal_cache[signal_key], cfg, tf_name, start, now, lot_size, commission_per_trade)
            for cooldown in COOLDOWNS:
                trades = evaluate_potentials(potentials, cooldown)
                stats = summarize(trades)
                row = {
                    "timeframe": tf_name,
                    "confirm_points": params_row["confirm"],
                    "tp_points": params_row["tp"],
                    "sl_points": params_row["sl"],
                    "trailing_points": params_row["trail"],
                    "cooldown_minutes": cooldown,
                    **stats,
                }
                all_rows.append(row)
                if stats["trades"] >= 25 and (best_row is None or (row["net_pnl"], row["profit_factor"], -row["max_drawdown"]) > (best_row["net_pnl"], best_row["profit_factor"], -best_row["max_drawdown"])):
                    best_row = row
                    best_trades = trades
            if idx % 100 == 0:
                print(json.dumps({"timeframe": tf_name, "completed_param_sets": idx, "best": best_row}, default=str))

    ranked = sorted(all_rows, key=lambda r: (r["net_pnl"], r["profit_factor"], -r["max_drawdown"], r["trades"]), reverse=True)
    robust_ranked = [r for r in ranked if int(r["trades"]) >= 25]
    selected = best_row or (robust_ranked[0] if robust_ranked else ranked[0])
    selected_monthly = monthly_rows(best_trades)
    write_csv(OUT_DIR / "all_results.csv", ranked)
    write_csv(OUT_DIR / "top_robust_results.csv", robust_ranked[:100])
    write_csv(OUT_DIR / "selected_trades.csv", best_trades)
    write_csv(OUT_DIR / "selected_monthly.csv", selected_monthly)
    summary = {
        "source": "MT5 BTCUSD chunked copy_rates_range",
        "period_ist": [start.isoformat(), now.isoformat()],
        "fetch_start_ist": fetch_start.isoformat(),
        "available_candles": {tf: len(frame) for tf, frame in frames.items()},
        "latest_candle": {tf: pd.Timestamp(frame["time"].iloc[-1]).isoformat() for tf, frame in frames.items()},
        "settings_fixed": {
            "sma_length": 75,
            "session_filter_enabled": base_cfg.get("sma_session_filter_enabled", True),
            "lot_size": lot_size,
            "commission_per_trade": commission_per_trade,
            "cooldown_rule": "Only apply cooldown after SL exit with negative pnl",
        },
        "tested_parameter_sets_per_timeframe": len(params),
        "tested_cooldowns": COOLDOWNS,
        "selected_best_robust": selected,
        "selected_monthly": selected_monthly,
        "top_10_robust": robust_ranked[:10],
        "top_10_by_net_pnl": ranked[:10],
        "out_dir": str(OUT_DIR),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
