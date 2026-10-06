from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo
import re

import pandas as pd


TIMEZONES = {
    "Asia/Kolkata": "Asia/Kolkata",
    "Etc/UTC": "Etc/UTC",
    "Exchange": "Etc/UTC",
    "America/New_York": "America/New_York",
    "Europe/London": "Europe/London",
    "Asia/Dubai": "Asia/Dubai",
    "Asia/Singapore": "Asia/Singapore",
    "Asia/Tokyo": "Asia/Tokyo",
}


def _timestamp(value, timezone: str) -> datetime:
    stamp = pd.to_datetime(value, unit="s", utc=True) if isinstance(value, (int, float)) else pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.tz_convert(TIMEZONES.get(timezone, "Asia/Kolkata")).to_pydatetime()


def _in_session(value: datetime, session: str) -> bool:
    match = re.fullmatch(r"\s*(\d{2})(\d{2})-(\d{2})(\d{2})\s*", str(session or ""))
    if not match:
        return False
    sh, sm, eh, em = map(int, match.groups())
    start, end = sh * 60 + sm, eh * 60 + em
    now = value.hour * 60 + value.minute
    return start <= now < end if start < end else (now >= start or now < end) if start != end else False


def time_filter_status(timestamp, cfg: dict) -> tuple[bool, str]:
    if not bool(cfg.get("liquidity_time_restrictions_enabled", True)):
        return True, "time restrictions disabled"
    timezone = str(cfg.get("liquidity_timezone", "Asia/Kolkata"))
    if timezone == "Exchange":
        stamp = pd.to_datetime(timestamp, unit="s", utc=True) if isinstance(timestamp, (int, float)) else pd.Timestamp(timestamp)
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        local = (stamp + pd.Timedelta(hours=float(cfg.get("mt5_server_utc_offset_hours", 0) or 0))).to_pydatetime()
    else:
        local = _timestamp(timestamp, timezone)
    for index in range(1, 6):
        session = str(cfg.get(f"liquidity_restriction{index}", ""))
        if bool(cfg.get(f"liquidity_restriction{index}_enabled", index <= 3)) and _in_session(local, session):
            return False, f"restriction {index} ({session}) active at {local:%H:%M} {timezone}"
    return True, f"no configured restriction active at {local:%H:%M} {timezone}"


def _time_allowed(timestamp, cfg: dict) -> bool:
    return time_filter_status(timestamp, cfg)[0]


def _number(value: float) -> str:
    return f"{float(value):,.8f}".rstrip("0").rstrip(".")


def _signal_reason(side: str, symbol: str, timeframe: str, sweep: dict, confirmation: dict,
                   distance: float, cfg: dict, timezone: str) -> str:
    pivot_info = (f"pivot confirmed with {int(cfg.get('liquidity_sweep_lookback', 15) or 15)} left / "
                  f"{int(cfg.get('liquidity_sweep_right', 6) or 6)} right bars")
    if side == "sell":
        sweep_test = (f"bearish sweep candle OHLC {_number(sweep['open'])}/{_number(sweep['high'])}/"
                      f"{_number(sweep['low'])}/{_number(sweep['close'])}; high exceeded pivot high "
                      f"{_number(sweep['level'])} by {_number(sweep['penetration'])} "
                      f"(minimum {_number(distance)}), then closed back below it at {_number(sweep['close'])}")
        confirmation_test = (f"next candle OHLC {_number(confirmation['open'])}/{_number(confirmation['high'])}/"
                             f"{_number(confirmation['low'])}/{_number(confirmation['close'])}; close "
                             f"{'was below' if cfg.get('liquidity_sell_below_sweep_low', True) else 'did not need to be below'} "
                             f"the sweep-candle low {_number(sweep['low'])}")
    else:
        sweep_test = (f"bullish sweep candle OHLC {_number(sweep['open'])}/{_number(sweep['high'])}/"
                      f"{_number(sweep['low'])}/{_number(sweep['close'])}; low penetrated pivot low "
                      f"{_number(sweep['level'])} by {_number(sweep['penetration'])} "
                      f"(minimum {_number(distance)}), then closed back above it at {_number(sweep['close'])}")
        confirmation_test = (f"next candle OHLC {_number(confirmation['open'])}/{_number(confirmation['high'])}/"
                             f"{_number(confirmation['low'])}/{_number(confirmation['close'])}; close "
                             f"{'was above' if cfg.get('liquidity_buy_above_sweep_high', True) else 'did not need to be above'} "
                             f"the sweep-candle high {_number(sweep['high'])}")
    if cfg.get("liquidity_use_volume_sweep", False):
        volume_text = (f"volume oscillator {_number(sweep['volume_osc'])} exceeded "
                       f"{_number(cfg.get('liquidity_sweep_volume_threshold', 20))}")
    else:
        volume_text = "volume confirmation disabled"
    side_name = side.upper()
    adjective = "bearish" if side == "sell" else "bullish"
    time_text = (f"time restrictions enabled and passed on both candles ({timezone})"
                 if cfg.get("liquidity_time_restrictions_enabled", True) else "time restrictions disabled")
    return (f"{side_name} signal: {symbol} {timeframe}; {pivot_info}. Sweep candle {sweep['time']}: "
            f"{sweep_test}. Next candle {confirmation['time']}: {confirmation_test}. "
            f"{time_text}; {volume_text}. ATR is not an entry gate for Liquidity Sweep.")


def calculate_signal(frame: pd.DataFrame, cfg: dict, symbol: str | None = None) -> dict:
    columns = {str(column).lower(): column for column in frame.columns} if frame is not None else {}
    if frame is None or frame.empty or not all(name in columns for name in ("high", "low", "close")):
        return {"strategy": "liquidity_sweep", "strategy_label": "Liquidity Sweep", "combined": "neutral", "reason": "Waiting for OHLC candles", "events": []}

    closed = frame.iloc[:-1].copy() if len(frame) > 1 else frame.copy()
    if closed.empty:
        return {"strategy": "liquidity_sweep", "strategy_label": "Liquidity Sweep", "combined": "neutral", "reason": "Waiting for a closed candle", "events": []}
    high = pd.to_numeric(closed[columns["high"]], errors="coerce").to_numpy()
    low = pd.to_numeric(closed[columns["low"]], errors="coerce").to_numpy()
    close = pd.to_numeric(closed[columns["close"]], errors="coerce").to_numpy()
    open_values = pd.to_numeric(closed[columns["open"]], errors="coerce").to_numpy() if "open" in columns else close
    volume_col = next((columns[name] for name in ("volume", "tick_volume", "real_volume") if name in columns), None)
    volume = pd.to_numeric(closed[volume_col], errors="coerce").fillna(0.0) if volume_col else pd.Series(0.0, index=closed.index)
    volume_osc = 100.0 * (volume.ewm(span=5, adjust=False).mean() - volume.ewm(span=10, adjust=False).mean()) / volume.ewm(span=10, adjust=False).mean().replace(0, float("nan"))
    volume_osc = volume_osc.fillna(0.0).to_numpy()
    lookback = max(1, int(cfg.get("liquidity_sweep_lookback", 15) or 15))
    right = max(1, int(cfg.get("liquidity_sweep_right", 6) or 6))
    distance = max(0.0, float(cfg.get("liquidity_pip_size", 0.01) or 0.01)) * max(0.1, float(cfg.get("liquidity_break_pips", 0.1) or 0.1))
    require_back = bool(cfg.get("liquidity_require_close_back", True))
    use_volume = bool(cfg.get("liquidity_use_volume_sweep", False))
    vol_threshold = float(cfg.get("liquidity_sweep_volume_threshold", 20.0) or 0.0)
    if "time" in columns:
        raw_times = closed[columns["time"]]
        times = pd.to_datetime(raw_times, unit="s", utc=True).tolist() if pd.api.types.is_numeric_dtype(raw_times) else raw_times.tolist()
    else:
        times = closed.index.tolist()

    last_high = last_low = None
    bull_setup = bear_setup = None
    recent_events = []
    last_signal = "neutral"
    latest_signal_time = None
    latest_reason = "Waiting for a liquidity sweep"
    latest_details = {}
    timezone = str(cfg.get("liquidity_timezone", "Asia/Kolkata"))
    for i in range(len(closed)):
        pivot_index = i - right
        new_high = new_low = None
        if pivot_index >= lookback and i < len(closed):
            start = pivot_index - lookback
            hi_window = high[start:i + 1]
            lo_window = low[start:i + 1]
            if len(hi_window) == lookback + right + 1 and high[pivot_index] == max(hi_window) and (hi_window == high[pivot_index]).sum() == 1:
                new_high = high[pivot_index]
            if len(lo_window) == lookback + right + 1 and low[pivot_index] == min(lo_window) and (lo_window == low[pivot_index]).sum() == 1:
                new_low = low[pivot_index]
        if new_high is not None:
            last_high = float(new_high)
        if new_low is not None:
            last_low = float(new_low)

        stamp = times[i]
        allowed = _time_allowed(stamp, cfg)
        vol_ok = not use_volume or volume_osc[i] > vol_threshold
        if bool(cfg.get("liquidity_show_sweeps", True)) and allowed and vol_ok:
            if bull_setup is None and last_low is not None and low[i] <= last_low - distance and (not require_back or close[i] > last_low):
                bull_setup = {"index": i, "time": str(stamp), "level": last_low, "open": float(open_values[i]), "high": float(high[i]),
                              "low": float(low[i]), "close": float(close[i]), "penetration": float(last_low - low[i]),
                              "volume_osc": float(volume_osc[i])}
                recent_events.append({"type": "buy_sweep", "time": str(stamp), "key": f"{symbol}:liquidity:buy_sweep:{stamp}"})
            if bear_setup is None and last_high is not None and high[i] >= last_high + distance and (not require_back or close[i] < last_high):
                bear_setup = {"index": i, "time": str(stamp), "level": last_high, "open": float(open_values[i]), "high": float(high[i]),
                              "low": float(low[i]), "close": float(close[i]), "penetration": float(high[i] - last_high),
                              "volume_osc": float(volume_osc[i])}
                recent_events.append({"type": "sell_sweep", "time": str(stamp), "key": f"{symbol}:liquidity:sell_sweep:{stamp}"})

        if bool(cfg.get("liquidity_show_buy_sell", True)) and allowed:
            if bull_setup and i == bull_setup["index"] + 1 and (not bool(cfg.get("liquidity_buy_above_sweep_high", True)) or close[i] > bull_setup["high"]):
                last_signal, latest_signal_time = "buy", stamp
                confirmation = {"time": str(stamp), "open": float(open_values[i]), "high": float(high[i]),
                                "low": float(low[i]), "close": float(close[i])}
                latest_reason = _signal_reason("buy", symbol, str(cfg.get("liquidity_timeframe", "M3")),
                                               bull_setup, confirmation, distance, cfg, timezone)
                latest_details = {"signal_candle_time": str(stamp), "signal_open": confirmation["open"],
                                  "signal_close": confirmation["close"], "sweep_candle_time": bull_setup["time"], "sweep_candle_open": bull_setup["open"],
                                  "sweep_level": bull_setup["level"], "sweep_candle_high": bull_setup["high"],
                                  "sweep_candle_low": bull_setup["low"], "sweep_candle_close": bull_setup["close"],
                                  "sweep_penetration": bull_setup["penetration"], "minimum_break_distance": distance}
                recent_events.append({"type": "buy", "time": str(stamp), "key": f"{symbol}:liquidity:buy:{stamp}"})
                bull_setup = None
            if bear_setup and i == bear_setup["index"] + 1 and (not bool(cfg.get("liquidity_sell_below_sweep_low", True)) or close[i] < bear_setup["low"]):
                last_signal, latest_signal_time = "sell", stamp
                confirmation = {"time": str(stamp), "open": float(open_values[i]), "high": float(high[i]),
                                "low": float(low[i]), "close": float(close[i])}
                latest_reason = _signal_reason("sell", symbol, str(cfg.get("liquidity_timeframe", "M3")),
                                               bear_setup, confirmation, distance, cfg, timezone)
                latest_details = {"signal_candle_time": str(stamp), "signal_open": confirmation["open"],
                                  "signal_close": confirmation["close"], "sweep_candle_time": bear_setup["time"], "sweep_candle_open": bear_setup["open"],
                                  "sweep_level": bear_setup["level"], "sweep_candle_high": bear_setup["high"],
                                  "sweep_candle_low": bear_setup["low"], "sweep_candle_close": bear_setup["close"],
                                  "sweep_penetration": bear_setup["penetration"], "minimum_break_distance": distance}
                recent_events.append({"type": "sell", "time": str(stamp), "key": f"{symbol}:liquidity:sell:{stamp}"})
                bear_setup = None
        if bull_setup and i >= bull_setup["index"] + 1:
            bull_setup = None
        if bear_setup and i >= bear_setup["index"] + 1:
            bear_setup = None

    latest_time = times[-1]
    # Only expose current candle events, so the UI can alert once and never replay history.
    events = [event for event in recent_events if event["time"] == str(latest_time)]
    combined = last_signal if latest_signal_time == latest_time else "neutral"
    if combined == "neutral":
        latest_reason = "Waiting for a liquidity sweep" if not events else "Liquidity sweep detected; waiting for next-candle confirmation"
        latest_details = {}
    return {
        "strategy": "liquidity_sweep", "strategy_label": "Liquidity Sweep", "combined": combined,
        "reason": latest_reason, "signal_reason": latest_reason, "signal_time": str(latest_signal_time or latest_time),
        "notification_key": f"{symbol}:liquidity:{combined}:{latest_signal_time}" if combined != "neutral" else None,
        "events": events, "liquidity_sweep": {"events": events, "buy_sweep": any(e["type"] == "buy_sweep" for e in events),
            "sell_sweep": any(e["type"] == "sell_sweep" for e in events), "buy": any(e["type"] == "buy" for e in events),
            "sell": any(e["type"] == "sell" for e in events), "timeframe": cfg.get("liquidity_timeframe", "M3")},
        "timeframe": cfg.get("liquidity_timeframe", "M3"), "last_close": round(float(close[-1]), 8),
        "session_gate": "open" if _time_allowed(latest_time, cfg) else "blocked",
        **latest_details,
    }
