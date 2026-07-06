from __future__ import annotations

import argparse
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


OUT_DIR = ROOT / "data" / "backtests" / "kattyy_optimizer"


def strategy_grid() -> list[dict[str, Any]]:
    rows = []
    for lookback, rr, trend_filter, trend_period, buffer_pct, atr_mult, aggressive in itertools.product(
        [6, 8, 10, 12, 16],
        [1.0, 1.5, 2.0, 3.0],
        [False, True],
        [50, 100, 200],
        [0.0, 0.05, 0.10],
        [0.0, 0.25, 0.50],
        [False, True],
    ):
        rows.append(
            {
                "lookback": lookback,
                "rr": rr,
                "trend_filter": trend_filter,
                "trend_period": trend_period,
                "buffer_pct": buffer_pct,
                "atr_mult": atr_mult,
                "aggressive": aggressive,
                "entry_mode": "pullback_level",
            }
        )
    return rows


def exit_grid() -> list[dict[str, Any]]:
    return [
        {"exit_mode": "fixed_only", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "breakeven_100", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 100.0, "be_offset": 0.0},
        {"exit_mode": "breakeven_150_25", "trail_step": 0.0, "trail_mult": 0.0, "trail_activation": 0.0, "be_trigger": 150.0, "be_offset": 25.0},
        {"exit_mode": "trail_100x10", "trail_step": 100.0, "trail_mult": 10.0, "trail_activation": 100.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "trail_150x10", "trail_step": 150.0, "trail_mult": 10.0, "trail_activation": 150.0, "be_trigger": 0.0, "be_offset": 0.0},
        {"exit_mode": "trail_be", "trail_step": 100.0, "trail_mult": 10.0, "trail_activation": 100.0, "be_trigger": 100.0, "be_offset": 0.0},
    ]


def utc_hours(frame: pd.DataFrame) -> pd.Series:
    times = pd.to_datetime(frame["time"], errors="coerce")
    if times.dt.tz is None:
        times = times.dt.tz_localize("Asia/Kolkata", nonexistent="shift_forward", ambiguous="NaT")
    return times.dt.tz_convert("UTC").dt.hour


def session_filters(frame: pd.DataFrame) -> dict[str, pd.Series]:
    hour = utc_hours(frame)
    return {
        "all": pd.Series(True, index=frame.index),
        "asian_00_08": hour.between(0, 7),
        "london_08_16": hour.between(8, 15),
        "newyork_13_21": hour.between(13, 20),
        "london_ny_overlap_13_16": hour.between(13, 15),
    }


def volume_filters(frame: pd.DataFrame) -> dict[str, pd.Series]:
    volume = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0)
    filters = {"vol_none": pd.Series(True, index=frame.index)}
    for window in (10, 20, 50, 100):
        avg = volume.rolling(window).mean()
        for threshold in (1.2, 1.5, 2.0):
            filters[f"vol_gt_{threshold:g}x_avg{window}"] = volume > threshold * avg
    return filters


def combined_filter(session_name: str, volume_name: str, sessions: dict[str, pd.Series], volumes: dict[str, pd.Series]) -> pd.Series:
    return (sessions[session_name] & volumes[volume_name]).fillna(False)


def summarize_result(result: dict[str, Any], params: dict[str, Any], exit_cfg: dict[str, Any], session_name: str, volume_name: str) -> dict[str, Any]:
    summary = result["summary"]
    trades = result.get("trades", [])
    days = max(
        (pd.to_datetime(trades[-1]["exit_time"]) - pd.to_datetime(trades[0]["entry_time"])).total_seconds() / 86400,
        1 / 24,
    ) if trades else 1
    return {
        **params,
        **exit_cfg,
        "session": session_name,
        "volume_filter": volume_name,
        "total_trades": int(summary.get("total_trades", 0)),
        "win_rate": float(summary.get("win_rate", 0.0)),
        "net_pnl": float(summary.get("net_pnl", 0.0)),
        "profit_factor": float(summary.get("profit_factor", 0.0)),
        "expectancy": float(summary.get("expectancy", 0.0)),
        "max_drawdown": float(summary.get("max_drawdown", 0.0)),
        "avg_trade": float(summary.get("expectancy", 0.0)),
        "avg_win": float(summary.get("avg_win", 0.0)),
        "avg_loss": float(summary.get("avg_loss", 0.0)),
        "sharpe": float(summary.get("sharpe", 0.0)),
        "trades_per_day": round(int(summary.get("total_trades", 0)) / days, 2),
        "final_capital": float(summary.get("final_capital", 0.0)),
    }


def robustness_score(row: pd.Series) -> float:
    trades = float(row.get("total_trades", 0.0))
    if trades < 20:
        return -9999.0
    pf = min(float(row.get("profit_factor", 0.0)), 4.0)
    expectancy = float(row.get("expectancy", 0.0))
    sharpe = float(row.get("sharpe", 0.0))
    max_dd = abs(float(row.get("max_drawdown", 0.0)))
    net = float(row.get("net_pnl", 0.0))
    return (pf * 25.0) + (expectancy * 4.0) + (sharpe * 6.0) + (net / 100.0) - (max_dd / 75.0) + min(trades, 300.0) / 25.0


def run_grid(
    frame: pd.DataFrame,
    strategies: list[dict[str, Any]],
    exits: list[dict[str, Any]],
    filters: list[tuple[str, str, pd.Series]],
    starting_capital: float,
    lot_size: float,
    max_runs: int = 0,
) -> pd.DataFrame:
    rows = []
    run_count = 0
    for params in strategies:
        for exit_cfg in exits:
            for session_name, volume_name, allowed in filters:
                result = app.run_kattyy_managed_exit_backtest(
                    frame,
                    params,
                    exit_cfg,
                    lot_size,
                    starting_capital,
                    slippage_ticks=1,
                    fee_pct_per_side=0.04,
                    signal_filter=allowed,
                    filter_name=f"{session_name}+{volume_name}",
                )
                rows.append(summarize_result(result, params, exit_cfg, session_name, volume_name))
                run_count += 1
                if max_runs and run_count >= max_runs:
                    out = pd.DataFrame(rows)
                    out["score"] = out.apply(robustness_score, axis=1)
                    return out.sort_values("score", ascending=False).reset_index(drop=True)
    out = pd.DataFrame(rows)
    out["score"] = out.apply(robustness_score, axis=1)
    return out.sort_values("score", ascending=False).reset_index(drop=True)


def run_candidate_filters(
    frame: pd.DataFrame,
    candidates: pd.DataFrame,
    filters: list[tuple[str, str, pd.Series]],
    starting_capital: float,
    lot_size: float,
) -> pd.DataFrame:
    rows = []
    for _, candidate in candidates.iterrows():
        params = {k: candidate[k] for k in ["lookback", "rr", "trend_filter", "trend_period", "buffer_pct", "atr_mult", "aggressive", "entry_mode"]}
        params["lookback"] = int(params["lookback"])
        params["trend_period"] = int(params["trend_period"])
        params["trend_filter"] = bool(params["trend_filter"])
        params["aggressive"] = bool(params["aggressive"])
        exit_cfg = {k: candidate[k] for k in ["exit_mode", "trail_step", "trail_mult", "trail_activation", "be_trigger", "be_offset"]}
        for session_name, volume_name, allowed in filters:
            result = app.run_kattyy_managed_exit_backtest(
                frame,
                params,
                exit_cfg,
                lot_size,
                starting_capital,
                slippage_ticks=1,
                fee_pct_per_side=0.04,
                signal_filter=allowed,
                filter_name=f"{session_name}+{volume_name}",
            )
            rows.append(summarize_result(result, params, exit_cfg, session_name, volume_name))
    out = pd.DataFrame(rows)
    out["score"] = out.apply(robustness_score, axis=1)
    return out.sort_values("score", ascending=False).reset_index(drop=True)


def sensitivity(frame: pd.DataFrame, row: pd.Series, starting_capital: float, lot_size: float) -> pd.DataFrame:
    params = {k: row[k] for k in ["lookback", "rr", "trend_filter", "trend_period", "buffer_pct", "atr_mult", "aggressive", "entry_mode"]}
    params["lookback"] = int(params["lookback"])
    params["trend_period"] = int(params["trend_period"])
    params["trend_filter"] = bool(params["trend_filter"])
    params["aggressive"] = bool(params["aggressive"])
    exit_cfg = {k: row[k] for k in ["exit_mode", "trail_step", "trail_mult", "trail_activation", "be_trigger", "be_offset"]}
    sessions = session_filters(frame)
    volumes = volume_filters(frame)
    allowed = combined_filter(str(row["session"]), str(row["volume_filter"]), sessions, volumes)
    rows = []
    for slip in (0, 1, 2):
        for fee_label, fee in [("existing", None), ("0.02%", 0.02), ("0.04%", 0.04), ("0.06%", 0.06)]:
            result = app.run_kattyy_managed_exit_backtest(
                frame,
                params,
                exit_cfg,
                lot_size,
                starting_capital,
                slippage_ticks=slip,
                fee_pct_per_side=fee,
                signal_filter=allowed,
                filter_name=f"{row['session']}+{row['volume_filter']}",
            )
            rows.append({"slippage_ticks": slip, "fee_model": fee_label, **summarize_result(result, params, exit_cfg, str(row["session"]), str(row["volume_filter"]))})
    return pd.DataFrame(rows)


def walk_forward(frame: pd.DataFrame, candidates: pd.DataFrame, starting_capital: float, lot_size: float) -> pd.DataFrame:
    days = sorted(pd.to_datetime(frame["time"]).dt.floor("D").dropna().unique())
    rows = []
    if len(days) < 5:
        return pd.DataFrame(rows)
    top_candidates = candidates.head(50)
    for idx in range(0, len(days) - 3):
        train_days = days[idx : idx + 3]
        test_day = days[idx + 3]
        train = frame[pd.to_datetime(frame["time"]).dt.floor("D").isin(train_days)].copy()
        test = frame[pd.to_datetime(frame["time"]).dt.floor("D") == test_day].copy()
        if len(train) < 500 or len(test) < 100:
            continue
        sessions = session_filters(train)
        volumes = volume_filters(train)
        train_filters = [(r["session"], r["volume_filter"], combined_filter(r["session"], r["volume_filter"], sessions, volumes)) for _, r in top_candidates.iterrows()]
        strategies = []
        exits = []
        for _, r in top_candidates.iterrows():
            strategies.append({k: r[k] for k in ["lookback", "rr", "trend_filter", "trend_period", "buffer_pct", "atr_mult", "aggressive", "entry_mode"]})
            exits.append({k: r[k] for k in ["exit_mode", "trail_step", "trail_mult", "trail_activation", "be_trigger", "be_offset"]})
        train_rank = run_grid(train, strategies, exits, train_filters, starting_capital, lot_size, max_runs=200)
        if train_rank.empty:
            continue
        best = train_rank.iloc[0]
        test_sess = session_filters(test)
        test_vol = volume_filters(test)
        test_allowed = combined_filter(str(best["session"]), str(best["volume_filter"]), test_sess, test_vol)
        result = app.run_kattyy_managed_exit_backtest(
            test,
            {k: best[k] for k in ["lookback", "rr", "trend_filter", "trend_period", "buffer_pct", "atr_mult", "aggressive", "entry_mode"]},
            {k: best[k] for k in ["exit_mode", "trail_step", "trail_mult", "trail_activation", "be_trigger", "be_offset"]},
            lot_size,
            starting_capital,
            slippage_ticks=1,
            fee_pct_per_side=0.04,
            signal_filter=test_allowed,
            filter_name=f"{best['session']}+{best['volume_filter']}",
        )
        rows.append(
            {
                "train_start": str(pd.Timestamp(train_days[0]).date()),
                "train_end": str(pd.Timestamp(train_days[-1]).date()),
                "test_day": str(pd.Timestamp(test_day).date()),
                "selected_score": float(best["score"]),
                **summarize_result(result, dict(best), dict(best), str(best["session"]), str(best["volume_filter"])),
            }
        )
    return pd.DataFrame(rows)


def markdown_table(df: pd.DataFrame, cols: list[str], n: int = 20) -> str:
    if df.empty:
        return "No rows."
    return df.loc[:, [c for c in cols if c in df.columns]].head(n).to_markdown(index=False)


def write_report(frame: pd.DataFrame, ranked: pd.DataFrame, sensitivity_df: pd.DataFrame, wf: pd.DataFrame) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    session_summary = ranked.groupby("session").agg(
        configs=("score", "count"),
        best_score=("score", "max"),
        best_net_pnl=("net_pnl", "max"),
        median_expectancy=("expectancy", "median"),
        median_pf=("profit_factor", "median"),
        median_dd=("max_drawdown", "median"),
    ).reset_index().sort_values("best_score", ascending=False)
    volume_summary = ranked.groupby("volume_filter").agg(
        configs=("score", "count"),
        best_score=("score", "max"),
        best_net_pnl=("net_pnl", "max"),
        median_expectancy=("expectancy", "median"),
        median_pf=("profit_factor", "median"),
        median_dd=("max_drawdown", "median"),
    ).reset_index().sort_values("best_score", ascending=False)
    top = ranked.head(20).copy()
    top.insert(0, "rank", range(1, len(top) + 1))
    best = top.iloc[0] if not top.empty else None
    report = f"""# Kattyy BTC M1 Optimization Report

## Data

- Candles: {len(frame):,}
- Period: {frame['time'].iloc[0]} to {frame['time'].iloc[-1]}
- Distinct days: {pd.to_datetime(frame['time']).dt.date.nunique()}
- Validation note: this dataset is far shorter than the requested 3-month train / 1-month test walk-forward. I used rolling 3-day train / 1-day test windows where possible and treat all conclusions as provisional.

## Kattyy Behavior

Kattyy is a breakout/trend-continuation strategy. It builds rolling upper/lower structure levels, confirms breakouts with candle color and close direction, optionally filters by EMA trend, and can add aggressive EMA momentum entries. Stops are placed beyond recent candle structure and targets use fixed RR, with optional break-even and trailing management.

## Configurable Parameters

- `lookback`: rolling swing/Donchian window for breakout levels.
- `rr`: fixed reward-to-risk target multiple.
- `trend_filter`: requires price/EMA trend alignment when enabled.
- `trend_period`: EMA length used by the trend filter and momentum mode.
- `buffer_pct`: price-percent breakout buffer.
- `atr_mult`: ATR-based breakout buffer.
- `aggressive`: adds EMA momentum continuation signals.
- `entry_mode`: pullback re-entry lock mode used by the existing implementation.
- Exit parameters: `exit_mode`, `trail_step`, `trail_mult`, `trail_activation`, `be_trigger`, `be_offset`.
- Research filters: UTC session and relative-volume filters.

## Top 20 Configurations

{markdown_table(top, ['rank','score','lookback','rr','trend_filter','trend_period','buffer_pct','atr_mult','aggressive','exit_mode','session','volume_filter','total_trades','win_rate','net_pnl','profit_factor','expectancy','max_drawdown','avg_trade','sharpe','trades_per_day'], 20)}

## Best Configuration

{best.to_json(indent=2) if best is not None else 'No viable configuration found.'}

## Session Comparison

{markdown_table(session_summary, ['session','configs','best_score','best_net_pnl','median_expectancy','median_pf','median_dd'], 20)}

## Volume Filter Comparison

{markdown_table(volume_summary, ['volume_filter','configs','best_score','best_net_pnl','median_expectancy','median_pf','median_dd'], 20)}

## Sensitivity For Best Configuration

{markdown_table(sensitivity_df, ['slippage_ticks','fee_model','total_trades','win_rate','net_pnl','profit_factor','expectancy','max_drawdown','avg_win','avg_loss','sharpe'], 20)}

## Walk-Forward Results

{markdown_table(wf, ['train_start','train_end','test_day','session','volume_filter','total_trades','win_rate','net_pnl','profit_factor','expectancy','max_drawdown','sharpe'], 20)}

## Institutional Read

- A configuration is deployable only if it remains profitable under 0.04%-0.06% per-side fees and at least 1 tick slippage.
- Session and volume filters are judged by expectancy and drawdown, not by one lucky net-profit run.
- If walk-forward test rows are negative or sparse, the correct decision is no live deployment.
"""
    (OUT_DIR / "KATTYY_OPTIMIZATION_REPORT.md").write_text(report, encoding="utf-8")
    session_summary.to_csv(OUT_DIR / "session_summary.csv", index=False)
    volume_summary.to_csv(OUT_DIR / "volume_summary.csv", index=False)
    top.to_csv(OUT_DIR / "top20.csv", index=False)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--starting-capital", type=float, default=1000.0)
    parser.add_argument("--max-base-runs", type=int, default=0)
    parser.add_argument("--top-filter-candidates", type=int, default=75)
    args = parser.parse_args()
    started = time.time()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    frame = app.load_saved_btcusd_candles(None, None)
    lot_size = app.backtest_lot_size()

    base_filters = [("all", "vol_none", pd.Series(True, index=frame.index))]
    base = run_grid(frame, strategy_grid(), exit_grid(), base_filters, args.starting_capital, lot_size, max_runs=args.max_base_runs)
    base.to_csv(OUT_DIR / "base_grid.csv", index=False)

    sessions = session_filters(frame)
    volumes = volume_filters(frame)
    filter_pairs = [(s, v, combined_filter(s, v, sessions, volumes)) for s in sessions for v in volumes]
    candidate_rows = base.head(args.top_filter_candidates)
    filtered = run_candidate_filters(frame, candidate_rows, filter_pairs, args.starting_capital, lot_size)
    filtered.to_csv(OUT_DIR / "filtered_grid.csv", index=False)

    sens = sensitivity(frame, filtered.iloc[0], args.starting_capital, lot_size) if not filtered.empty else pd.DataFrame()
    sens.to_csv(OUT_DIR / "best_sensitivity.csv", index=False)
    wf = walk_forward(frame, filtered, args.starting_capital, lot_size)
    wf.to_csv(OUT_DIR / "walk_forward.csv", index=False)
    write_report(frame, filtered, sens, wf)
    summary = {
        "seconds": round(time.time() - started, 2),
        "candles": len(frame),
        "base_runs": len(base),
        "filtered_runs": len(filtered),
        "best": filtered.iloc[0].to_dict() if not filtered.empty else None,
        "report": str((OUT_DIR / "KATTYY_OPTIMIZATION_REPORT.md").relative_to(ROOT)),
    }
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
