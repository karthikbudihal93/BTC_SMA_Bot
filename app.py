"""
MT5 Algo Bot - Flask Server
Run: python mt5_bot/app.py
"""
from __future__ import annotations

import csv
import datetime as dt
import atexit
import json
import math
import os
import threading
import time
import urllib.request
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import MetaTrader5 as mt5
import subprocess
import pandas as pd
from flask import Flask, jsonify, render_template, request
from flask_cors import CORS

import adaptive_supertrend_strategy
import codex_strategy
import kattyy_strategy
import liquidity_sweep_strategy
from signal_history import SignalHistory
from Stratergy.zero_lag_trend_signals import ZeroLagTrendSignals
from tradingview_atr import latest_atr


APP_DIR = Path(__file__).resolve().parent
REPO_ROOT = APP_DIR
DATA_DIR = REPO_ROOT / "data"
LOGS_DIR = REPO_ROOT / "logs"
CONFIG_FILE = DATA_DIR / "config.json"
TRADE_LOG_CSV_FILE = LOGS_DIR / "trades.csv"
TRADE_LOG_JSON_FILE = LOGS_DIR / "trades.json"
PNL_CSV_FILE = LOGS_DIR / "daily_pnl.csv"
TRADE_LOG_PAGE_SIZE = 20
TRADE_LOG_PAGE_WINDOW = 4
MARKET_SYMBOLS = ("BTCUSD", "XAUUSD")
FOREX_FACTORY_WEEK_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
TRADE_LOG_FIELDS = [
    "time",
    "event",
    "mode",
    "symbol",
    "type",
    "volume",
    "open",
    "exit",
    "stop_loss",
    "take_profit",
    "pnl",
    "opened_at",
    "closed_at",
    "exit_reason",
    "status",
    "id",
    "position_id",
    "trade_date",
    "trade_time",
    "entry_price",
    "exit_price",
    "lot_size",
    "commission",
    "swap",
    "net_pnl",
    "signal_candle_time",
    "signal_open",
    "signal_close",
    "signal_sma",
    "signal_upper_confirm",
    "signal_lower_confirm",
    "atr_points",
    "atr_price",
    "atr_period",
    "atr_min_points",
    "signal_reason",
    "payload_json",
]
SIGNAL_LOG_FIELDS = (
    "signal_candle_time",
    "signal_open",
    "signal_close",
    "signal_sma",
    "signal_upper_confirm",
    "signal_lower_confirm",
    "atr_points",
    "atr_price",
    "atr_period",
    "atr_min_points",
    "signal_reason",
)
PNL_FIELDS = ["date", "trades", "total_pnl"]

TIMEFRAMES = {
    "M1": mt5.TIMEFRAME_M1,
    "M2": mt5.TIMEFRAME_M2,
    "M3": mt5.TIMEFRAME_M3,
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
}
INDIA_TZ = ZoneInfo("Asia/Kolkata")
SMA_SESSION_TIMEZONES = {
    "UTC": "UTC",
    "Exchange Server": "Exchange Server",
    "India (IST)": "Asia/Kolkata",
    "New York": "America/New_York",
    "London": "Europe/London",
    "Frankfurt": "Europe/Berlin",
    "Zurich": "Europe/Zurich",
    "Dubai": "Asia/Dubai",
    "Singapore": "Asia/Singapore",
    "Hong Kong": "Asia/Hong_Kong",
    "Shanghai": "Asia/Shanghai",
    "Tokyo": "Asia/Tokyo",
    "Sydney": "Australia/Sydney",
    "Wellington": "Pacific/Auckland",
}

# directory to store candle CSV files
CANDLES_DIR = DATA_DIR / "candles"
# fields for candle CSV files
CANDLE_FIELDS = ["date", "time", "open", "high", "low", "close", "volume", "atr"]
TICK_CSV_FILE = DATA_DIR / "btcusd_ticks.csv"
TICK_FIELDS = ["date", "time", "symbol", "bid", "ask", "last", "volume", "source_time"]

# candle worker controls
candle_thread: threading.Thread | None = None
candles_stop_event = threading.Event()
tick_thread: threading.Thread | None = None
ticks_stop_event = threading.Event()
last_tick_csv_key: tuple[str, str, str] | None = None
tick_built_candles: dict[str, dict[str, Any]] = {}

DEFAULT_CONFIG = {
    "symbol": "BTCUSD",
    "run_scope": "BTCUSD",
    "volume": 0.01,
    "volume_btc": 0.2,
    "volume_xau": 0.05,
    "zero_lag_length": 70,
    "zero_lag_multiplier": 1.2,
    "rsi_signal_timeframe": "M5",
    "rsi_signal_period": 14,
    "rsi_signal_oversold": 28.0,
    "rsi_signal_overbought": 73.0,
    "sma_rsi_period": 30,
    "sma_rsi_oversold": 26.0,
    "sma_rsi_overbought": 72.0,
    "mode": "paper",
    "allow_live_trading": False,
    "strategy_mode": "kattyy",
    "daily_stop_loss_limit_usd": 50.0,
    "sl_pct": 0.5,
    "trailing_sl_pct": 0.0,
    "trailing_step_points": 0.0,
    "trailing_buffer_multiplier": 10.0,
    "break_even_trigger_points": 0.0,
    "break_even_offset_points": 0.0,
    "atr_period": 14,
    "atr_min_points": 30.0,
    "atr_min_points_btc": 30.0,
    "atr_min_points_xau": 1.5,
    "atr_max_points": 100.0,
    "atr_max_points_btc": 100.0,
    "atr_max_points_xau": 8.5,
    "risk_reward": 1.5,
    "fast_ema": 5,
    "slow_ema": 39,
    "rsi_period": 14,
    "rsi_buy_above": 52,
    "rsi_sell_below": 48,
    "kattyy_lookback_period": 5,
    "kattyy_rr_ratio": 1.5,
    "kattyy_use_trend_filter": True,
    "kattyy_trend_period": 100,
    "kattyy_breakout_buffer_pct": 0.0,
    "kattyy_breakout_atr_multiplier": 0.0,
    "kattyy_aggressive_mode": True,
    "kattyy_entry_mode": "immediate",
    "kattyy_volume_filter_enabled": True,
    "kattyy_volume_filter_window": 20,
    "kattyy_volume_filter_multiplier": 2.0,
    "kattyy_session_filter_enabled": True,
    "kattyy_session_ist_start": "07:00",
    "kattyy_session_ist_end": "01:00",
    "kattyy_session_utc_start": 13,
    "kattyy_session_utc_end": 21,
    "codex_fast_ema": 6,
    "codex_slow_ema": 21,
    "codex_trend_ema": 50,
    "codex_atr_period": 14,
    "codex_breakout_lookback": 10,
    "codex_volume_window": 20,
    "codex_volume_multiplier": 1.5,
    "codex_min_body_atr": 0.05,
    "codex_min_atr_points": 20.0,
    "codex_max_atr_points": 500.0,
    "codex_sl_points": 160.0,
    "codex_min_sl_points": 80.0,
    "codex_max_sl_points": 160.0,
    "codex_rr": 4.0,
    "codex_point_size": 1.0,
    "codex_session_filter_enabled": True,
    "codex_session_utc_start": 13,
    "codex_session_utc_end": 21,
    "sma_length": 75,
    "sma_timeframe": "M1",
    "sma_source": "close",
    "sma_offset": 0,
    "sma_tp_points": 800.0,
    "sma_sl_points": 250.0,
    "sma_trailing_points": 0.0,
    "liquidity_timeframe": "M3",
    "liquidity_sweep_lookback": 15,
    "liquidity_sweep_right": 6,
    "liquidity_pip_size": 0.01,
    "liquidity_break_pips": 0.1,
    "liquidity_require_close_back": True,
    "liquidity_use_volume_sweep": False,
    "liquidity_sweep_volume_threshold": 20.0,
    "liquidity_show_sweeps": True,
    "liquidity_show_buy_sell": True,
    "liquidity_buy_above_sweep_high": True,
    "liquidity_sell_below_sweep_low": True,
    "liquidity_time_restrictions_enabled": True,
    "liquidity_timezone": "Asia/Kolkata",
    "liquidity_restriction1_enabled": True,
    "liquidity_restriction1": "0000-0400",
    "liquidity_restriction2_enabled": True,
    "liquidity_restriction2": "1000-1100",
    "liquidity_restriction3_enabled": True,
    "liquidity_restriction3": "1700-1800",
    "liquidity_restriction4_enabled": False,
    "liquidity_restriction4": "1800-1900",
    "liquidity_restriction5_enabled": False,
    "liquidity_restriction5": "1900-2000",
    "liquidity_sl_distance": 120.0,
    "liquidity_tp_distance": 450.0,
    "liquidity_trailing_activation": 250.0,
    "liquidity_trailing_distance": 250.0,
    "sma_confirm_points": 75.0,
    "sma_point_size": 1.0,
    "sma_post_sl_cooldown_minutes": 120,
    "sma_blocked_entry_hours_ist": [
        {"enabled": True, "label": "Block 1", "start": "00:00", "end": "01:00"},
        {"enabled": True, "label": "Block 2", "start": "01:00", "end": "02:00"},
        {"enabled": True, "label": "Block 3", "start": "03:00", "end": "04:00"},
        {"enabled": True, "label": "Block 4", "start": "09:00", "end": "10:00"},
        {"enabled": True, "label": "Block 5", "start": "15:00", "end": "16:00"},
        {"enabled": True, "label": "Block 6", "start": "16:00", "end": "17:00"},
        {"enabled": True, "label": "Block 7", "start": "17:00", "end": "18:00"},
    ],
    "sma_reentry_breakout_points": 0.0,
    "sma_chop_filter_enabled": False,
    "sma_chop_lookback_bars": 45,
    "sma_chop_max_range_points": 0.0,
    "sma_session_filter_enabled": False,
    "sma_session_timezone": "India (IST)",
    "sma_asian_session_start": "00:00",
    "sma_asian_session_end": "00:00",
    "sma_london_session_start": "00:00",
    "sma_london_session_end": "00:00",
    "sma_new_york_session_start": "00:00",
    "sma_new_york_session_end": "00:00",
    "adaptive_st_atr_length": 10,
    "adaptive_st_supertrend_factor": 3.0,
    "adaptive_st_training_period": 100,
    "adaptive_st_high_vol_percentile": 0.75,
    "adaptive_st_medium_vol_percentile": 0.50,
    "adaptive_st_low_vol_percentile": 0.25,
    "atr_dashboard_symbol": "BTCUSDT",
    "atr_dashboard_timeframe": "1m",
    "atr_dashboard_length": 10,
    "ml_model_path": "",
    "ml_lookback_window": 50,
    "ml_confidence_threshold": 0.55,
    "ml_prediction_horizon": 1,
    "ml_retrain_interval_minutes": 60,
    "ml_supertrend_period": 10,
    "ml_supertrend_multiplier": 3.0,
    "ml_use_trend_filter": True,
    "candle_timeframe": "M1",
    "candle_count": 160,
    "poll_seconds": 3,
    "max_open_positions": 1,
    "magic": 628517300,
    "comment": "MT5 Algo Bot",
    "mt5_login": 25434850,
    "mt5_server": "VantageMarkets-Demo",
    "mt5_server_utc_offset_hours": 3,
    "mt5_path": r"C:\Program Files\MetaTrader 5\terminal64.exe",
    "vantage_web_trade_url": "",
    "vantage_username": "",
    "vantage_password": "",
    "notifications_enabled": False,
    "whatsapp_enabled": False,
    "signal_notifications_enabled": False,
}

app = Flask(__name__)
CORS(app)
APP_VERSION = "trade-journal-csv-v2"

config: dict[str, Any] = {}
trade_log: list[dict[str, Any]] = []
state_lock = threading.Lock()
mt5_lock = threading.Lock()
bot_thread: threading.Thread | None = None
stop_event = threading.Event()

bot_state: dict[str, Any] = {
    "running": False,
    "status": "idle",
    "mode": "paper",
    "strategy_mode": "kattyy",
    "symbol": "BTCUSD",
    "run_scope": "BTCUSD",
    "price": None,
    "bid": None,
    "ask": None,
    "account": {},
    "positions": [],
    "open_position": None,
    "paper_position": None,
    "paper_positions": {},
    "signals": {
        "strategy": "ema",
        "strategy_label": "EMA / RSI",
        "ema": {"signal": "neutral"},
        "rsi": {"signal": "neutral"},
        "combined": "neutral",
        "reason": "waiting",
    },
    "last_update": None,
    "last_error": None,
    "dashboard_atr": {},
    "blocked_reason": None,
    "paper_pnl": 0.0,
    "paper_pnl_by_symbol": {},
    "trades_today": 0,
    "last_trailing_report": None,
    "trailing_reports": [],
    "trail_marks": {},
    "kattyy_reentry_lock": None,
    "sma_rsi_reversal_state": {},
    "markets": {},
}
dashboard_atr_cache: dict[str, Any] = {"key": None, "fetched_at": 0.0, "data": {}}
dashboard_atr_lock = threading.Lock()
dashboard_atr_refreshing = False
market_news_cache: dict[str, Any] = {"fetched_at": 0.0, "data": {}}


def utc_now() -> str:
    return india_now().isoformat(timespec="seconds")


def fetch_dashboard_atr(key: tuple[str, str, int]) -> None:
    global dashboard_atr_refreshing
    symbol, timeframe, length = key
    try:
        try:
            data = latest_atr(symbol=symbol, timeframe=timeframe, length=length)
            data["ok"] = True
        except Exception as exc:
            data = {"ok": False, "symbol": symbol, "timeframe": timeframe,
                    "length": length, "error": str(exc)}
        with dashboard_atr_lock:
            dashboard_atr_cache.update(key=key, fetched_at=time.monotonic(), data=data)
        with state_lock:
            bot_state["dashboard_atr"] = data
    finally:
        with dashboard_atr_lock:
            dashboard_atr_refreshing = False


def refresh_dashboard_atr(force: bool = False) -> dict[str, Any]:
    global dashboard_atr_refreshing
    symbol = str(config.get("atr_dashboard_symbol", "BTCUSDT") or "BTCUSDT").upper()
    timeframe = str(config.get("atr_dashboard_timeframe", "3m") or "3m")
    length = int(config.get("atr_dashboard_length", 10) or 10)
    key = (symbol, timeframe, length)
    with dashboard_atr_lock:
        cached = dashboard_atr_cache["data"] if dashboard_atr_cache["key"] == key else {}
        expired = time.monotonic() - dashboard_atr_cache["fetched_at"] >= 30
        if (force or not cached or expired) and not dashboard_atr_refreshing:
            dashboard_atr_refreshing = True
            try:
                threading.Thread(target=fetch_dashboard_atr, args=(key,), daemon=True).start()
            except RuntimeError:
                dashboard_atr_refreshing = False
        return cached


def parse_event_datetime(value: Any) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(INDIA_TZ)


def impacted_components(currency: str, title: str) -> list[str]:
    cur = str(currency or "").upper()
    event = str(title or "").lower()
    components: list[str] = []
    if cur == "USD":
        components.extend(["BTCUSD", "XAUUSD", "USD pairs", "US indices"])
        if any(word in event for word in ("fed", "fomc", "powell", "pce", "cpi", "gdp", "claims", "payroll", "employment", "income", "spending", "durable")):
            components.extend(["US yields", "risk sentiment"])
        if any(word in event for word in ("oil", "gas", "crude", "inventory", "storage")):
            components.append("energy markets")
    elif cur == "CNY":
        components.extend(["BTCUSD", "XAUUSD", "Asian risk sentiment", "CNH/CNY proxies"])
    elif cur == "JPY":
        components.extend(["JPY pairs", "Asian session risk", "XAUUSD"])
    elif cur in {"EUR", "GBP", "CHF"}:
        components.extend([f"{cur} pairs", "DXY cross-pressure", "XAUUSD"])
    elif cur in {"AUD", "NZD", "CAD"}:
        components.extend([f"{cur} pairs", "commodities", "risk sentiment"])
        if cur == "CAD" or any(word in event for word in ("oil", "gas", "energy")):
            components.append("energy markets")
    else:
        components.extend([f"{cur} pairs" if cur else "FX market", "risk sentiment"])
    return list(dict.fromkeys(components))


def impact_rank(value: str) -> int:
    return {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "NON-ECONOMIC": 3}.get(str(value or "").upper(), 4)


def fetch_today_market_news(force: bool = False) -> dict[str, Any]:
    now = time.time()
    cached = market_news_cache.get("data") or {}
    if not force and cached and now - float(market_news_cache.get("fetched_at", 0.0) or 0.0) < 300:
        return cached

    today = india_now().date()
    request = urllib.request.Request(
        FOREX_FACTORY_WEEK_URL,
        headers={"User-Agent": "mt5-bot-market-news/1.0"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        rows = json.loads(response.read().decode("utf-8"))

    events: list[dict[str, Any]] = []
    for row in rows:
        event_time = parse_event_datetime(row.get("date"))
        if event_time is None or event_time.date() != today:
            continue
        currency = str(row.get("country") or "").upper()
        title = str(row.get("title") or "").strip()
        impact = str(row.get("impact") or "Unknown").strip()
        events.append(
            {
                "time_ist": event_time.strftime("%H:%M"),
                "datetime_ist": event_time.isoformat(timespec="seconds"),
                "currency": currency,
                "impact": impact,
                "title": title,
                "actual": row.get("actual") or "",
                "forecast": row.get("forecast") or "",
                "previous": row.get("previous") or "",
                "components": impacted_components(currency, title),
            }
        )
    events.sort(key=lambda item: (item["datetime_ist"], impact_rank(item["impact"]), item["currency"], item["title"]))
    data = {
        "ok": True,
        "source": "ForexFactory / Fair Economy weekly calendar feed",
        "source_url": FOREX_FACTORY_WEEK_URL,
        "date_ist": today.isoformat(),
        "timezone": "Asia/Kolkata",
        "fetched_at": india_now().isoformat(timespec="seconds"),
        "events": events,
    }
    market_news_cache.update({"fetched_at": now, "data": data})
    return data


def india_now() -> dt.datetime:
    return dt.datetime.now().astimezone().astimezone(INDIA_TZ)


def to_india_datetime(value: Any | None = None) -> dt.datetime:
    if value is None or value == "":
        return india_now()
    if isinstance(value, dt.datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        parsed = dt.datetime.fromtimestamp(float(value), dt.timezone.utc)
    else:
        text = str(value)
        try:
            parsed = dt.datetime.fromisoformat(text)
        except ValueError:
            return india_now()
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(INDIA_TZ)


def india_date_time(value: Any | None = None, include_seconds: bool = True) -> tuple[str, str]:
    local = to_india_datetime(value)
    return local.date().isoformat(), local.time().isoformat(timespec="seconds" if include_seconds else "minutes")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(exist_ok=True)
    LOGS_DIR.mkdir(exist_ok=True)
    CANDLES_DIR.mkdir(parents=True, exist_ok=True)


def backup_corrupt_csv(path: Path) -> None:
    if not path.exists():
        return
    stamp = india_now().strftime("%Y%m%d_%H%M%S")
    backup = path.with_suffix(path.suffix + f".corrupt_{stamp}.bak")
    try:
        path.replace(backup)
    except Exception:
        pass


def load_config() -> dict[str, Any]:
    global config
    ensure_dirs()
    if CONFIG_FILE.exists():
        config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    else:
        config = DEFAULT_CONFIG.copy()
    raw_sma_blocked_hours = config.get("sma_blocked_entry_hours_ist") if "sma_blocked_entry_hours_ist" in config else []
    for key, value in DEFAULT_CONFIG.items():
        config.setdefault(key, value)
    config.pop("trailing_activation_pct", None)
    config.pop("trailing_activation_points", None)
    config["symbol"] = normalize_market_symbol(config.get("symbol", "BTCUSD"))
    config["run_scope"] = normalize_market_symbol(config.get("run_scope") or config.get("symbol") or "BTCUSD")
    config["candle_timeframe"] = normalize_timeframe(config.get("candle_timeframe"), "M1")
    config["sma_timeframe"] = normalize_timeframe(config.get("sma_timeframe") or config.get("candle_timeframe"), "M1")
    config["liquidity_timeframe"] = "M3"
    config["sma_blocked_entry_hours_ist"] = sanitize_sma_blocked_entry_hours(raw_sma_blocked_hours)
    save_config()
    with state_lock:
        bot_state["mode"] = config.get("mode", "paper")
        bot_state["strategy_mode"] = str(config.get("strategy_mode", "ema")).lower()
        bot_state["symbol"] = config.get("symbol", "BTCUSD")
        bot_state["run_scope"] = config.get("run_scope", config.get("symbol", "BTCUSD"))
    return config


def save_config() -> None:
    ensure_dirs()
    CONFIG_FILE.write_text(json.dumps(config, indent=2), encoding="utf-8")


def normalize_market_symbol(symbol: Any) -> str:
    value = str(symbol or "BTCUSD").upper().strip()
    if value in MARKET_SYMBOLS:
        return value
    if value in ("BOTH", "ALL"):
        return "BOTH"
    return "BTCUSD"


def configured_run_symbols() -> list[str]:
    scope = normalize_market_symbol(config.get("run_scope") or config.get("symbol") or "BTCUSD")
    if scope == "BOTH":
        return list(MARKET_SYMBOLS)
    if scope in MARKET_SYMBOLS:
        return [scope]
    return ["BTCUSD"]


def normalize_timeframe(value: Any, default: str = "M5") -> str:
    tf = str(value or default).upper().strip()
    return tf if tf in TIMEFRAMES else default


def sma_timeframe() -> str:
    return normalize_timeframe(config.get("sma_timeframe") or config.get("candle_timeframe"), "M1")


def strategy_timeframe() -> str:
    if str(config.get("strategy_mode", "")).lower() == "sma50":
        return sma_timeframe()
    if str(config.get("strategy_mode", "")).lower() == "liquidity_sweep":
        return "M3"
    return normalize_timeframe(config.get("candle_timeframe"), "M5")


def strategy_candle_count() -> int:
    base = int(config.get("candle_count", 160) or 160)
    if str(config.get("strategy_mode", "")).lower() == "sma50":
        base = max(base, int(config.get("sma_length", 75) or 75) + int(config.get("atr_period", 14) or 14) + 10)
    if str(config.get("strategy_mode", "")).lower() == "liquidity_sweep":
        base = max(base, int(config.get("liquidity_sweep_lookback", 15) or 15) * 3 + int(config.get("liquidity_sweep_right", 6) or 6) + 20)
    return base


def requested_view_symbol() -> str:
    try:
        value = request.args.get("symbol") or request.args.get("view")
    except RuntimeError:
        value = None
    return normalize_market_symbol(value or config.get("symbol") or "BTCUSD")


def selected_symbol_or_default(symbol: Any | None = None) -> str:
    return normalize_market_symbol(symbol or config.get("symbol") or "BTCUSD")


def symbol_volume(symbol: str | None = None) -> float:
    sym = normalize_market_symbol(symbol or config.get("symbol") or "BTCUSD")
    if sym == "XAUUSD":
        return float(config.get("volume_xau", config.get("volume", 0.05)) or 0.05)
    if sym == "BTCUSD":
        return float(config.get("volume_btc", config.get("volume", 0.2)) or 0.2)
    return float(config.get("volume", 0.01) or 0.01)


def paper_position_store() -> dict[str, dict[str, Any]]:
    store = bot_state.setdefault("paper_positions", {})
    if not isinstance(store, dict):
        store = {}
        bot_state["paper_positions"] = store
    return store


def paper_position_for(symbol: str) -> dict[str, Any] | None:
    return paper_position_store().get(normalize_market_symbol(symbol))


def set_paper_position(symbol: str, position: dict[str, Any] | None) -> None:
    sym = normalize_market_symbol(symbol)
    with state_lock:
        store = paper_position_store()
        if position is None:
            store.pop(sym, None)
        else:
            store[sym] = position


def paper_pnl_for(symbol: str) -> float:
    sym = normalize_market_symbol(symbol)
    pnl_map = bot_state.get("paper_pnl_by_symbol", {}) or {}
    return round(float(pnl_map.get(sym, 0.0) or 0.0), 2)


def update_paper_pnl(symbol: str, delta: float) -> None:
    sym = normalize_market_symbol(symbol)
    with state_lock:
        pnl_map = bot_state.setdefault("paper_pnl_by_symbol", {})
        pnl_map[sym] = round(float(pnl_map.get(sym, 0.0) or 0.0) + float(delta or 0.0), 2)
        bot_state["paper_pnl"] = round(sum(float(v or 0.0) for v in pnl_map.values()), 2)


def trade_row_to_csv_row(trade: dict[str, Any]) -> dict[str, str]:
    payload = json.dumps(trade, default=str, ensure_ascii=False)
    row = {field: "" for field in TRADE_LOG_FIELDS}
    for key in (
        "time",
        "event",
        "mode",
        "symbol",
        "type",
        "volume",
        "open",
        "exit",
        "stop_loss",
        "take_profit",
        "pnl",
        "opened_at",
        "closed_at",
        "exit_reason",
        "status",
        "id",
        "position_id",
        "trade_date",
        "trade_time",
        "entry_price",
        "exit_price",
        "lot_size",
        "commission",
        "swap",
        "net_pnl",
        *SIGNAL_LOG_FIELDS,
    ):
        value = trade.get(key)
        if value is not None:
            row[key] = str(value)
    row["payload_json"] = payload
    return row


def csv_row_to_trade(row: dict[str, str]) -> dict[str, Any]:
    payload = row.get("payload_json") or ""
    if payload:
        try:
            trade = json.loads(payload)
            if isinstance(trade, dict):
                return trade
        except Exception:
            pass
    trade: dict[str, Any] = {}
    for key in TRADE_LOG_FIELDS:
        if key == "payload_json":
            continue
        value = row.get(key)
        if value not in (None, ""):
            trade[key] = value
    return trade


def number_value(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def trade_position_key(trade: dict[str, Any]) -> str:
    return str(trade.get("position_id") or trade.get("id") or "")


def read_trade_store() -> list[dict[str, Any]]:
    ensure_dirs()
    if TRADE_LOG_CSV_FILE.exists():
        try:
            with TRADE_LOG_CSV_FILE.open("r", encoding="utf-8", newline="") as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    backup_corrupt_csv(TRADE_LOG_CSV_FILE)
                    return []
                return [csv_row_to_trade(row) for row in reader]
        except Exception:
            backup_corrupt_csv(TRADE_LOG_CSV_FILE)
            return []
    if TRADE_LOG_JSON_FILE.exists():
        try:
            rows = json.loads(TRADE_LOG_JSON_FILE.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                return rows
        except Exception:
            pass
    return []


def save_trades() -> None:
    ensure_dirs()
    with TRADE_LOG_CSV_FILE.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TRADE_LOG_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for trade in trade_log:
            writer.writerow(trade_row_to_csv_row(trade))


def restore_open_paper_positions_from_log() -> None:
    if str(config.get("mode", "")).lower() != "paper":
        return
    open_entries: dict[str, dict[str, Any]] = {}
    closed_ids: set[str] = set()
    for trade in trade_log:
        pos_id = trade_position_key(trade)
        if not pos_id:
            continue
        if trade.get("event") == "EXIT":
            closed_ids.add(pos_id)
            open_entries.pop(pos_id, None)
        elif trade.get("event") == "ENTRY" and str(trade.get("mode", "")).lower() == "paper":
            open_entries[pos_id] = trade
    for pos_id, trade in open_entries.items():
        if pos_id in closed_ids:
            continue
        symbol = selected_symbol_or_default(trade.get("symbol"))
        restored = dict(trade)
        restored.update(
            {
                "id": trade.get("id") or pos_id,
                "symbol": symbol,
                "mode": "paper",
                "status": "open",
                "open": number_value(trade.get("open")) or number_value(trade.get("entry_price")) or trade.get("open"),
                "volume": number_value(trade.get("volume")) or number_value(trade.get("lot_size")) or trade.get("volume"),
                "stop_loss": number_value(trade.get("stop_loss")) or trade.get("stop_loss"),
                "take_profit": number_value(trade.get("take_profit")) or trade.get("take_profit"),
                "fixed_stop_loss": number_value(trade.get("fixed_stop_loss")) or number_value(trade.get("stop_loss")) or trade.get("stop_loss"),
                "fixed_take_profit": number_value(trade.get("fixed_take_profit")) or number_value(trade.get("take_profit")) or trade.get("take_profit"),
                "opened_at": trade.get("opened_at") or trade.get("time"),
            }
        )
        set_paper_position(symbol, restored)


def load_trades() -> None:
    global trade_log
    ensure_dirs()
    trade_log = dedupe_trades(read_trade_store())
    restore_open_paper_positions_from_log()
    save_trades()
    save_daily_pnl(trade_page_data(1, 1).get("calendar", {}).get("days", {}))


def trade_unique_key(trade: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(trade.get("event") or ""),
        trade_position_key(trade),
        str(trade.get("time") or trade.get("closed_at") or trade.get("opened_at") or ""),
        str(trade.get("exit") or trade.get("open") or ""),
    )


def dedupe_trades(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str, str]] = set()
    clean: list[dict[str, Any]] = []
    for row in rows:
        if row.get("event") not in ("ENTRY", "EXIT", "ADJUSTMENT"):
            continue
        key = trade_unique_key(row)
        if key in seen:
            continue
        seen.add(key)
        clean.append(enrich_trade_row(row.get("event", ""), row))
    return clean


def deal_costs_from_trade(trade: dict[str, Any]) -> tuple[float, float, float]:
    broker_result = trade.get("broker_result")
    commission = 0.0
    swap = 0.0
    fee = 0.0
    if isinstance(broker_result, dict):
        deals = broker_result.get("history_deals")
        if isinstance(deals, list):
            for raw in deals:
                if isinstance(raw, dict):
                    commission += float(raw.get("commission") or 0.0)
                    swap += float(raw.get("swap") or 0.0)
                    fee += float(raw.get("fee") or 0.0)
        else:
            commission += float(broker_result.get("commission") or 0.0)
            swap += float(broker_result.get("swap") or 0.0)
            fee += float(broker_result.get("fee") or 0.0)
    return commission, swap, fee


def enrich_trade_row(event: str, trade: dict[str, Any]) -> dict[str, Any]:
    row = dict(trade)
    row["event"] = event or row.get("event")
    event_time = row.get("closed_at") if row.get("event") == "EXIT" else row.get("opened_at")
    event_time = row.get("time") or event_time
    local_dt = to_india_datetime(event_time)
    row["time"] = local_dt.isoformat(timespec="seconds")
    row["trade_date"] = local_dt.date().isoformat()
    row["trade_time"] = local_dt.time().isoformat(timespec="seconds")
    row["entry_price"] = row.get("entry_price") or row.get("open") or ""
    row["exit_price"] = row.get("exit_price") or row.get("exit") or ""
    row["lot_size"] = row.get("lot_size") or row.get("volume") or ""
    commission, swap, fee = deal_costs_from_trade(row)
    row["commission"] = round(float(row.get("commission") or commission or 0.0), 2)
    row["swap"] = round(float(row.get("swap") or swap or 0.0), 2)
    pnl = number_value(row.get("pnl"))
    if pnl is not None:
        row["net_pnl"] = round(pnl + commission + swap + fee, 2)
    return row


def save_daily_pnl(days: dict[str, dict[str, Any]]) -> None:
    ensure_dirs()
    with PNL_CSV_FILE.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=PNL_FIELDS)
        writer.writeheader()
        for day in sorted(days):
            row = days[day]
            writer.writerow({"date": day, "trades": row.get("trades", 0), "total_pnl": row.get("pnl", 0.0)})


def active_position_map() -> dict[str, dict[str, Any]]:
    positions = bot_state.get("positions_all") or bot_state.get("positions", []) or []
    return {str(pos.get("id")): pos for pos in positions if pos.get("id") is not None}


def deal_entry_out_value() -> int | None:
    return getattr(mt5, "DEAL_ENTRY_OUT", None)


def deal_type_label(deal_type: Any) -> str:
    if deal_type == getattr(mt5, "DEAL_TYPE_BUY", object()):
        return "BUY"
    if deal_type == getattr(mt5, "DEAL_TYPE_SELL", object()):
        return "SELL"
    return str(deal_type or "")


def deal_time_iso(raw_deal: dict[str, Any]) -> str:
    timestamp = raw_deal.get("time")
    if timestamp:
        server_offset = float(config.get("mt5_server_utc_offset_hours", 3) or 0)
        server_time = dt.datetime.fromtimestamp(int(timestamp), dt.timezone.utc)
        utc_time = server_time - dt.timedelta(hours=server_offset)
        return utc_time.astimezone(INDIA_TZ).isoformat(timespec="seconds")
    return utc_now()


def journal_time_for_trade(trade: dict[str, Any]) -> str | None:
    if trade.get("event") == "EXIT" and trade.get("exit_reason") == "mt5_history":
        broker_result = trade.get("broker_result")
        history_deals = broker_result.get("history_deals") if isinstance(broker_result, dict) else None
        if isinstance(history_deals, list) and history_deals:
            raw_deals = [raw for raw in history_deals if isinstance(raw, dict)]
            if raw_deals:
                raw_deals.sort(key=lambda raw: raw.get("time") or 0)
                return deal_time_iso(raw_deals[-1])
    return trade.get("time") or trade.get("closed_at") or trade.get("opened_at")


def history_exit_rows_for_positions(position_ids: set[str], all_trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not position_ids:
        return []
    dated_entries = []
    for trade in all_trades:
        if trade.get("event") != "ENTRY" or trade_position_key(trade) not in position_ids:
            continue
        try:
            dated_entries.append(dt.datetime.fromisoformat(str(trade.get("time") or trade.get("opened_at"))))
        except (TypeError, ValueError):
            pass
    from_date = (min(dated_entries) - dt.timedelta(days=3)) if dated_entries else (dt.datetime.now(dt.timezone.utc).astimezone() - dt.timedelta(days=90))
    to_date = dt.datetime.now(dt.timezone.utc).astimezone() + dt.timedelta(days=1)

    ok, err = mt5_connect()
    if not ok:
        return []
    deals = mt5.history_deals_get(from_date, to_date) or []

    entry_out = deal_entry_out_value()
    exits_by_position: dict[str, list[dict[str, Any]]] = {}
    for deal in deals:
        raw = deal._asdict()
        position_id = str(raw.get("position_id") or raw.get("order") or "")
        if position_id not in position_ids:
            continue
        if entry_out is not None and raw.get("entry") != entry_out:
            continue
        exits_by_position.setdefault(position_id, []).append(raw)

    rows = []
    for position_id, exit_deals in exits_by_position.items():
        exit_deals.sort(key=lambda raw: raw.get("time") or 0)
        last_deal = exit_deals[-1]
        pnl = sum(float(raw.get(key) or 0.0) for raw in exit_deals for key in ("profit", "swap", "commission", "fee"))
        rows.append(
            {
                "time": deal_time_iso(last_deal),
                "event": "EXIT",
                "id": position_id,
                "position_id": position_id,
                "mode": "live",
                "symbol": last_deal.get("symbol"),
                "type": deal_type_label(last_deal.get("type")),
                "volume": sum(float(raw.get("volume") or 0.0) for raw in exit_deals),
                "exit": last_deal.get("price"),
                "pnl": round(pnl, 2),
                "exit_reason": "mt5_history",
                "closed_at": deal_time_iso(last_deal),
                "broker_result": {"history_deals": exit_deals},
            }
        )
    return rows


def sync_missing_live_exits(all_trades: list[dict[str, Any]], active_ids: set[str] | None = None) -> list[dict[str, Any]]:
    global trade_log
    trades_by_id: dict[str, list[dict[str, Any]]] = {}
    for trade in all_trades:
        pos_id = trade_position_key(trade)
        if pos_id:
            trades_by_id.setdefault(pos_id, []).append(trade)

    active_ids = set(active_position_map().keys()) if active_ids is None else {str(pos_id) for pos_id in active_ids if pos_id}
    missing_exit_ids = {
        pos_id
        for pos_id, rows in trades_by_id.items()
        if any(row.get("event") == "ENTRY" and row.get("mode") == "live" for row in rows)
        and not any(row.get("event") == "EXIT" for row in rows)
        and pos_id not in active_ids
    }
    exit_rows = history_exit_rows_for_positions(missing_exit_ids, all_trades)
    if not exit_rows:
        return all_trades
    existing = {trade_unique_key(row) for row in all_trades}
    new_rows = [row for row in exit_rows if trade_unique_key(enrich_trade_row("EXIT", row)) not in existing]
    if not new_rows:
        return all_trades
    trade_log = dedupe_trades([*all_trades, *new_rows])
    save_trades()
    return trade_log


def trade_day_key(value: Any) -> str:
    if not value:
        return ""
    try:
        return dt.datetime.fromisoformat(str(value)).date().isoformat()
    except ValueError:
        return str(value)[:10]


def build_calendar_summary(display_trades: list[dict[str, Any]]) -> dict[str, Any]:
    days: dict[str, dict[str, Any]] = {}
    for trade in display_trades:
        day = trade_day_key(trade.get("exit_time") or trade.get("time"))
        if not day:
            continue
        row = days.setdefault(day, {"date": day, "trades": 0, "pnl": 0.0, "wins": 0, "losses": 0, "open": 0, "adjustments": 0})
        pnl = number_value(trade.get("pnl"))
        if trade.get("status") == "adjustment":
            row["adjustments"] += 1
        else:
            row["trades"] += 1
        if trade.get("status") == "open":
            row["open"] += 1
        if pnl is not None:
            row["pnl"] += pnl
        if trade.get("status") not in ("open", "adjustment") and pnl is not None:
            if pnl > 0:
                row["wins"] += 1
            elif pnl < 0:
                row["losses"] += 1
    for row in days.values():
        row["pnl"] = round(row["pnl"], 2)
    return {"days": days}


candle_atr_cache: dict[Path, tuple[tuple[int, ...], tuple[list[dt.datetime], list[float]]]] = {}
candle_atr_lock = threading.Lock()


def candle_atr_series(symbol: Any) -> tuple[list[dt.datetime], list[float]]:
    path = candle_csv_path(normalize_market_symbol(symbol), "M1")
    with candle_atr_lock:
        try:
            with path.open("r", encoding="utf-8", newline="") as file:
                info = os.fstat(file.fileno())
                version = (info.st_ino, info.st_mtime_ns, info.st_size)
                cached = candle_atr_cache.get(path)
                if cached and cached[0] == version:
                    return cached[1]

                times: list[dt.datetime] = []
                values: list[float] = []
                for row in normalized_candle_rows(csv.DictReader(file)):
                    atr = number_value(row["atr"])
                    if atr is None:
                        continue
                    try:
                        stamp = dt.datetime.fromisoformat(
                            f"{row['date']}T{row['time'][:5]}:00"
                        ).replace(tzinfo=INDIA_TZ)
                    except ValueError:
                        continue
                    times.append(stamp)
                    values.append(round(atr, 2))
        except (OSError, UnicodeError, csv.Error):
            return [], []

        series = (times, values)
        candle_atr_cache[path] = (version, series)
        return series


def candle_atr_at_or_before(symbol: Any, event_time: Any, series: tuple[list[dt.datetime], list[float]] | None = None) -> float | None:
    if not event_time:
        return None
    try:
        target = to_india_datetime(event_time)
    except Exception:
        return None
    times, values = series if series is not None else candle_atr_series(symbol)
    if not times:
        return None
    index = bisect_right(times, target) - 1
    return values[index] if index >= 0 else None


def trade_page_data(page: int = 1, page_size: int = TRADE_LOG_PAGE_SIZE, symbol: str | None = None) -> dict[str, Any]:
    """Load trades from CSV and add live P/L from MT5 for open positions."""
    all_trades = sync_missing_live_exits(read_trade_store())
    view_symbol = normalize_market_symbol(symbol) if symbol else None
    open_positions = active_position_map()
    atr_series_cache: dict[str, tuple[list[dt.datetime], list[float]]] = {}

    def trade_atr_value(symbol_value: Any, event_time: Any) -> float | None:
        sym = normalize_market_symbol(symbol_value)
        if sym not in atr_series_cache:
            atr_series_cache[sym] = candle_atr_series(sym)
        return candle_atr_at_or_before(sym, event_time, atr_series_cache[sym])
    
    adjustments: list[dict[str, Any]] = []
    for trade in all_trades:
        if trade.get("event") != "ADJUSTMENT":
            continue
        if view_symbol and view_symbol in MARKET_SYMBOLS and normalize_market_symbol(trade.get("symbol")) != view_symbol:
            continue
        adj_time = trade.get("time") or trade.get("closed_at") or trade.get("opened_at")
        adj_pnl = number_value(trade.get("pnl")) or number_value(trade.get("net_pnl")) or 0.0
        adjustments.append(
            {
                "position_id": trade_position_key(trade) or trade.get("id"),
                "time": adj_time,
                "exit_time": adj_time,
                "mode": trade.get("mode") or "manual",
                "symbol": trade.get("symbol") or "",
                "type": "ADJUSTMENT",
                "volume": "",
                "open": None,
                "exit": None,
                "stop_loss": None,
                "take_profit": None,
                "pnl": round(adj_pnl, 2),
                "exit_reason": trade.get("exit_reason") or trade.get("signal_reason") or "manual correction",
                "status": "adjustment",
                "atr_price": None,
                "entry_atr_price": None,
                "exit_atr_price": None,
                "atr_points": None,
                "signal_candle_time": None,
                "signal_reason": trade.get("signal_reason") or trade.get("exit_reason") or "manual correction",
            }
        )

    # Group trades by position_id
    trades_by_id: dict[str, list[dict[str, Any]]] = {}
    for trade in all_trades:
        if view_symbol and view_symbol in MARKET_SYMBOLS and normalize_market_symbol(trade.get("symbol")) != view_symbol:
            continue
        pos_id = trade_position_key(trade)
        if pos_id:
            if pos_id not in trades_by_id:
                trades_by_id[pos_id] = []
            trades_by_id[pos_id].append(trade)
    
    # Build completed trades (with both ENTRY and EXIT) and open trades
    all_display_trades = []
    
    for pos_id, trades in trades_by_id.items():
        entry_trade = next((t for t in trades if t.get("event") == "ENTRY"), None)
        exit_trade = next((t for t in trades if t.get("event") == "EXIT"), None)
        
        if entry_trade and exit_trade:
            exit_pnl = number_value(exit_trade.get("pnl"))
            entry_time = journal_time_for_trade(entry_trade)
            exit_time = journal_time_for_trade(exit_trade)
            trade_symbol = entry_trade.get("symbol")
            entry_atr_price = entry_trade.get("atr_price") or trade_atr_value(trade_symbol, entry_time)
            exit_atr_price = exit_trade.get("atr_price") or trade_atr_value(trade_symbol, exit_time) or entry_atr_price
            # Closed trade with final P/L
            merged = {
                "position_id": pos_id,
                "time": entry_time,
                "exit_time": exit_time,
                "mode": entry_trade.get("mode"),
                "symbol": entry_trade.get("symbol"),
                "type": entry_trade.get("type"),
                "volume": entry_trade.get("volume"),
                "open": entry_trade.get("open"),
                "exit": exit_trade.get("exit"),
                "stop_loss": entry_trade.get("stop_loss"),
                "take_profit": entry_trade.get("take_profit"),
                "pnl": round(exit_pnl, 2) if exit_pnl is not None else exit_trade.get("pnl"),
                "exit_reason": exit_trade.get("exit_reason"),
                "status": "closed",
                "atr_price": exit_atr_price,
                "entry_atr_price": entry_atr_price,
                "exit_atr_price": exit_atr_price,
                "atr_points": exit_trade.get("atr_points") or entry_trade.get("atr_points"),
                "entry_atr_points": entry_trade.get("atr_points"),
                "exit_atr_points": exit_trade.get("atr_points"),
                "signal_candle_time": entry_trade.get("signal_candle_time"),
                "signal_open": entry_trade.get("signal_open"),
                "signal_close": entry_trade.get("signal_close"),
                "signal_sma": entry_trade.get("signal_sma"),
                "signal_upper_confirm": entry_trade.get("signal_upper_confirm"),
                "signal_lower_confirm": entry_trade.get("signal_lower_confirm"),
                "signal_reason": entry_trade.get("signal_reason"),
                "duration_seconds": None,
            }
            # Calculate duration if both times available
            if entry_time and exit_time:
                try:
                    entry_dt = dt.datetime.fromisoformat(str(entry_time))
                    exit_dt = dt.datetime.fromisoformat(str(exit_time))
                    merged["duration_seconds"] = int((exit_dt - entry_dt).total_seconds())
                except:
                    pass
            all_display_trades.append(merged)
        elif entry_trade and not exit_trade:
            # Open trade - try to get live P/L from bot_state (current positions)
            live_pnl = None
            current_atr = None
            current_atr_price = None
            try:
                live_pos = open_positions.get(str(pos_id))
                if live_pos:
                    live_pnl = live_pos.get("profit")
                    current_atr = live_pos.get("atr_points")
                    current_atr_price = live_pos.get("atr_price")
            except:
                pass
            if live_pnl is None and str(entry_trade.get("mode", "")).lower() == "paper":
                paper_pos = paper_position_for(entry_trade.get("symbol"))
                if paper_pos and str(paper_pos.get("id")) == str(pos_id):
                    live_pnl = paper_pos.get("profit") or paper_pos.get("unrealized")
            current_context = current_atr_trade_context(entry_trade.get("symbol"))
            if current_atr in (None, ""):
                current_atr = current_context.get("atr_points")
            if current_atr_price in (None, ""):
                current_atr_price = current_context.get("atr_price")
            entry_atr_price = entry_trade.get("atr_price") or trade_atr_value(entry_trade.get("symbol"), entry_trade.get("time"))
            
            merged = {
                "position_id": pos_id,
                "time": entry_trade.get("time"),
                "exit_time": None,
                "mode": entry_trade.get("mode"),
                "symbol": entry_trade.get("symbol"),
                "type": entry_trade.get("type"),
                "volume": entry_trade.get("volume"),
                "open": entry_trade.get("open"),
                "exit": None,
                "stop_loss": entry_trade.get("stop_loss"),
                "take_profit": entry_trade.get("take_profit"),
                "pnl": live_pnl,
                "exit_reason": None,
                "status": "open",
                "atr_price": current_atr_price or entry_atr_price,
                "entry_atr_price": entry_atr_price,
                "atr_points": current_atr or entry_trade.get("atr_points"),
                "entry_atr_points": entry_trade.get("atr_points"),
                "signal_candle_time": entry_trade.get("signal_candle_time"),
                "signal_open": entry_trade.get("signal_open"),
                "signal_close": entry_trade.get("signal_close"),
                "signal_sma": entry_trade.get("signal_sma"),
                "signal_upper_confirm": entry_trade.get("signal_upper_confirm"),
                "signal_lower_confirm": entry_trade.get("signal_lower_confirm"),
                "signal_reason": entry_trade.get("signal_reason"),
            }
            all_display_trades.append(merged)
    
    all_display_trades.extend(adjustments)

    # Sort by exit time (or entry time if still open) descending (newest first)
    all_display_trades.sort(key=lambda t: t.get("exit_time") or t.get("time") or "", reverse=True)
    realized_pnl = 0.0
    open_pnl = 0.0
    closed_trades = 0
    open_trades = 0
    winning_trades = 0
    losing_trades = 0
    for trade in all_display_trades:
        pnl = number_value(trade.get("pnl"))
        if trade.get("status") == "adjustment":
            if pnl is not None:
                realized_pnl += pnl
        elif trade.get("status") == "closed":
            closed_trades += 1
            if pnl is not None:
                realized_pnl += pnl
                if pnl > 0:
                    winning_trades += 1
                elif pnl < 0:
                    losing_trades += 1
        else:
            open_trades += 1
            if pnl is not None:
                open_pnl += pnl

    summary = {
        "total_trades": len(all_display_trades),
        "closed_trades": closed_trades,
        "open_trades": open_trades,
        "winning_trades": winning_trades,
        "losing_trades": losing_trades,
        "realized_pnl": round(realized_pnl, 2),
        "open_pnl": round(open_pnl, 2),
        "net_pnl": round(realized_pnl + open_pnl, 2),
        "win_rate": round((winning_trades / closed_trades) * 100, 2) if closed_trades else 0.0,
        "source": str(TRADE_LOG_CSV_FILE),
    }
    
    total = len(all_display_trades)
    page_size = max(1, int(page_size))
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(int(page), total_pages))
    start = (page - 1) * page_size
    end = start + page_size
    items = all_display_trades[start:end]
    
    result = {
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": total_pages,
        "summary": summary,
        "calendar": build_calendar_summary(all_display_trades),
        "items": items,
    }
    save_daily_pnl(result["calendar"].get("days", {}))
    return result


def codex_mt5_args() -> dict[str, str]:
    path = Path.home() / ".codex" / "config.toml"
    if not path.exists():
        return {}
    try:
        import tomllib

        cfg = tomllib.loads(path.read_text(encoding="utf-8"))
        args = cfg.get("mcp_servers", {}).get("metatrader", {}).get("args", [])
        return {
            args[i].lstrip("-"): args[i + 1]
            for i in range(0, len(args), 2)
            if i + 1 < len(args) and str(args[i]).startswith("--")
        }
    except Exception:
        return {}


def mt5_credentials() -> dict[str, Any]:
    mcp_args = codex_mt5_args()
    login = os.getenv("MT5_LOGIN") or config.get("mt5_login") or mcp_args.get("login")
    password = os.getenv("MT5_PASSWORD") or config.get("mt5_password") or mcp_args.get("password")
    server = os.getenv("MT5_SERVER") or config.get("mt5_server") or mcp_args.get("server")
    path = os.getenv("MT5_PATH") or config.get("mt5_path") or mcp_args.get("path")
    return {
        "login": int(login) if login else None,
        "password": password,
        "server": server,
        "path": path,
    }


def mt5_connect() -> tuple[bool, str | None]:
    creds = mt5_credentials()
    if not creds["login"] or not creds["password"] or not creds["server"]:
        return False, "Missing MT5 login/password/server. Set MT5_PASSWORD env var or Codex MCP config."
    with mt5_lock:
        try:
            if mt5.terminal_info():
                return True, None
        except Exception:
            pass
        # If terminal not running, try to launch it (Windows) using configured path
        path = creds.get("path")
        if path:
            try:
                term_path = Path(path)
                if term_path.exists():
                    try:
                        subprocess.Popen([str(term_path)])
                        # give the terminal some time to start and initialize IPC
                        time.sleep(8)
                    except Exception:
                        # ignore subprocess launch errors, we'll still try initialize
                        pass
            except Exception:
                pass
        ok = mt5.initialize(
            path=creds["path"],
            login=creds["login"],
            password=creds["password"],
            server=creds["server"],
            timeout=15000,
        )
        if not ok:
            return False, str(mt5.last_error())
    return True, None


def mt5_disconnect() -> None:
    with mt5_lock:
        try:
            mt5.shutdown()
        except Exception:
            pass


def mt5_terminal_trade_status() -> tuple[bool, str | None]:
    try:
        info = mt5.terminal_info()
    except Exception as exc:
        return False, str(exc)
    if not info:
        return False, "MT5 terminal is not connected"
    if not bool(getattr(info, "trade_allowed", True)):
        return False, "MT5 AutoTrading is disabled in the terminal. Enable the Algo Trading / AutoTrading button and retry."
    if bool(getattr(info, "tradeapi_disabled", False)):
        return False, "MT5 trade API is disabled in the terminal"
    return True, None


def account_snapshot() -> dict[str, Any]:
    info = mt5.account_info()
    if not info:
        return {}
    raw = info._asdict()
    return {
        "login": raw.get("login"),
        "server": raw.get("server"),
        "balance": raw.get("balance"),
        "equity": raw.get("equity"),
        "profit": raw.get("profit"),
        "margin": raw.get("margin"),
        "free_margin": raw.get("margin_free"),
        "margin_level": raw.get("margin_level"),
        "currency": raw.get("currency"),
        "leverage": raw.get("leverage"),
    }


def entry_risk_snapshot(position_id: Any, symbol: str | None = None) -> dict[str, Any]:
    key = str(position_id or "")
    if not key:
        return {}
    rows = trade_log or read_trade_store()
    for trade in reversed(rows):
        if trade.get("event") != "ENTRY":
            continue
        if trade_position_key(trade) != key:
            continue
        if symbol and normalize_market_symbol(trade.get("symbol")) != normalize_market_symbol(symbol):
            continue
        return {
            "fixed_stop_loss": trade.get("stop_loss"),
            "fixed_take_profit": trade.get("take_profit"),
            "entry_time": trade.get("time") or trade.get("opened_at"),
            "atr_price": trade.get("atr_price"),
            "entry_atr_price": trade.get("atr_price"),
            "atr_points": trade.get("atr_points"),
            "entry_atr_points": trade.get("atr_points"),
        }
    return {}


def positions_snapshot(symbol: str | None = None) -> list[dict[str, Any]]:
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    rows = []
    for pos in positions or []:
        raw = pos._asdict()
        position_id = raw.get("ticket")
        pos_symbol = raw.get("symbol")
        entry_risk = entry_risk_snapshot(position_id, pos_symbol)
        rows.append(
            {
                "id": position_id,
                "time": dt.datetime.fromtimestamp(raw.get("time", 0), dt.timezone.utc).astimezone(INDIA_TZ).isoformat(timespec="seconds"),
                "symbol": pos_symbol,
                "type": "BUY" if raw.get("type") == mt5.POSITION_TYPE_BUY else "SELL",
                "volume": raw.get("volume"),
                "open": raw.get("price_open"),
                "current": raw.get("price_current"),
                "stop_loss": raw.get("sl"),
                "take_profit": raw.get("tp"),
                "fixed_stop_loss": entry_risk.get("fixed_stop_loss"),
                "fixed_take_profit": entry_risk.get("fixed_take_profit"),
                "atr_price": entry_risk.get("atr_price"),
                "entry_atr_price": entry_risk.get("entry_atr_price"),
                "atr_points": entry_risk.get("atr_points"),
                "entry_atr_points": entry_risk.get("entry_atr_points"),
                "profit": raw.get("profit"),
                "magic": raw.get("magic"),
            }
        )
    return rows


def latest_tick(symbol: str) -> dict[str, Any]:
    mt5.symbol_select(symbol, True)
    last_error: str | None = None
    for _ in range(8):
        tick = mt5.symbol_info_tick(symbol)
        if tick and tick.ask > 0 and tick.bid >= 0:
            return {
                "bid": float(tick.bid),
                "ask": float(tick.ask),
                "last": float(tick.last),
                "volume": float(getattr(tick, "volume_real", 0.0) or getattr(tick, "volume", 0.0) or 0.0),
                "time": dt.datetime.fromtimestamp(tick.time, dt.timezone.utc).astimezone(INDIA_TZ).isoformat(timespec="seconds"),
            }
        info = mt5.symbol_info(symbol)
        if info and float(getattr(info, "ask", 0.0) or 0.0) > 0 and float(getattr(info, "bid", 0.0) or 0.0) >= 0:
            raw_time = int(getattr(info, "time", 0) or 0)
            return {
                "bid": float(getattr(info, "bid", 0.0) or 0.0),
                "ask": float(getattr(info, "ask", 0.0) or 0.0),
                "last": float(getattr(info, "last", 0.0) or 0.0),
                "volume": float(getattr(info, "volume_real", 0.0) or getattr(info, "volume", 0.0) or 0.0),
                "time": dt.datetime.fromtimestamp(raw_time, dt.timezone.utc).astimezone(INDIA_TZ).isoformat(timespec="seconds") if raw_time else utc_now(),
            }
        last_error = str(mt5.last_error())
        time.sleep(0.35)
    raise RuntimeError(f"No valid tick for {symbol}" + (f" ({last_error})" if last_error else ""))


def candles(symbol: str, timeframe: str, count: int) -> pd.DataFrame:
    timeframe = normalize_timeframe(timeframe, "M5")
    tf = TIMEFRAMES.get(timeframe, mt5.TIMEFRAME_M5)
    mt5.symbol_select(symbol, True)
    rates = mt5.copy_rates_from_pos(symbol, tf, 0, int(count))
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No candles for {symbol}")
    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata")
    return df


# --- Candle CSV storage and worker ---
def candle_csv_path(symbol: str, timeframe: str) -> Path:
    sym = normalize_market_symbol(symbol)
    tf = str(timeframe).upper()
    return CANDLES_DIR / f"{sym}_{tf}.csv"


def ensure_candles_dir() -> None:
    CANDLES_DIR.mkdir(parents=True, exist_ok=True)


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                backup_corrupt_csv(path)
                return []
            return list(reader)
    except Exception:
        backup_corrupt_csv(path)
        return []


def candle_key(row: dict[str, Any]) -> tuple[str, str]:
    if row.get("date") and "T" in str(row.get("date")):
        local = to_india_datetime(row.get("date"))
        return local.date().isoformat(), local.time().isoformat(timespec="minutes")
    if row.get("date") and row.get("time"):
        return str(row.get("date")), str(row.get("time"))[:5]
    value = row.get("time")
    if value:
        local = to_india_datetime(value)
        return local.date().isoformat(), local.time().isoformat(timespec="minutes")
    return "", ""


def normalized_candle_rows(rows: Iterable[dict[str, str]]) -> Iterator[dict[str, str]]:
    for row in rows:
        try:
            if row.get("date") and "T" in str(row.get("date")):
                date_s, time_s = candle_key(row)
                yield {
                    "date": date_s,
                    "time": time_s,
                    "open": str(float(row.get("time") or 0.0)),
                    "high": str(float(row.get("open") or 0.0)),
                    "low": str(float(row.get("high") or 0.0)),
                    "close": str(float(row.get("low") or 0.0)),
                    "volume": candle_volume_value(row.get("close"), row.get("volume")),
                    "atr": format_optional_float(row.get("atr"), 4),
                }
                continue
            date_s, time_s = candle_key(row)
            yield {
                "date": date_s,
                "time": time_s,
                "open": str(float(row.get("open") or 0.0)),
                "high": str(float(row.get("high") or 0.0)),
                "low": str(float(row.get("low") or 0.0)),
                "close": str(float(row.get("close") or 0.0)),
                "volume": str(row.get("volume") or row.get("tick_volume") or ""),
                "atr": format_optional_float(row.get("atr"), 4),
            }
        except Exception:
            continue


def read_candle_rows(path: Path) -> list[dict[str, str]]:
    return list(normalized_candle_rows(read_csv_rows(path)))


def ensure_candle_schema(path: Path) -> None:
    if not path.exists():
        return
    try:
        with path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, [])
        if header != CANDLE_FIELDS:
            rewrite_candle_rows(path, read_candle_rows(path))
    except Exception:
        backup_corrupt_csv(path)


def candle_volume_value(*values: Any) -> str:
    for value in values:
        if value is None or value == "":
            continue
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return str(value)
        if math.isfinite(numeric):
            return str(int(numeric)) if numeric.is_integer() else f"{numeric:.8f}".rstrip("0").rstrip(".")
    return ""


def candle_volume_score(value: Any) -> int:
    normalized = candle_volume_value(value)
    if normalized == "":
        return -1
    try:
        return 1 if float(normalized) > 0 else 0
    except ValueError:
        return 1


def format_optional_float(value: Any, digits: int = 2) -> str:
    if value in (None, ""):
        return ""
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(numeric):
        return ""
    return f"{numeric:.{digits}f}"


def symbol_point_size(symbol: str) -> float:
    symbol_info = mt5.symbol_info(symbol)
    point = float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else 0.0
    return point if point > 0 else 0.01


def calculate_candle_atr_values(rows: list[dict[str, Any]], symbol: str, period: int | None = None) -> list[float | None]:
    if not rows:
        return []
    atr_period = max(1, int(period or config.get("atr_period", 14) or 14))
    values: list[float | None] = []
    true_ranges: list[float] = []
    previous_close: float | None = None
    for row in rows:
        try:
            high = float(row.get("high") or 0.0)
            low = float(row.get("low") or 0.0)
            close = float(row.get("close") or 0.0)
        except (TypeError, ValueError):
            values.append(None)
            previous_close = None
            continue
        if previous_close is None:
            tr = high - low
        else:
            tr = max(high - low, abs(high - previous_close), abs(low - previous_close))
        true_ranges.append(tr)
        if len(true_ranges) >= atr_period:
            atr_price = sum(true_ranges[-atr_period:]) / atr_period
            values.append(round(atr_price, 4))
        else:
            values.append(None)
        previous_close = close
    return values


def candle_atr_for_new_row(symbol: str, rows: list[dict[str, Any]], new_row: dict[str, Any]) -> str:
    values = calculate_candle_atr_values([*rows, new_row], symbol)
    return format_optional_float(values[-1] if values else None, 4)


def append_candle_row(symbol: str, timeframe: str, time_iso: str, open_v: float, high_v: float, low_v: float, close_v: float, tick_volume: int | float | None = None) -> bool:
    ensure_candles_dir()
    path = candle_csv_path(symbol, timeframe)
    ensure_candle_schema(path)
    date_s, time_s = india_date_time(time_iso, include_seconds=False)
    rows = read_candle_rows(path)
    if any(row.get("date") == date_s and row.get("time") == time_s for row in rows):
        return False
    new_row = {
        "date": date_s,
        "time": time_s,
        "open": f"{float(open_v):.8f}",
        "high": f"{float(high_v):.8f}",
        "low": f"{float(low_v):.8f}",
        "close": f"{float(close_v):.8f}",
        "volume": candle_volume_value(tick_volume),
    }
    new_row["atr"] = candle_atr_for_new_row(symbol, rows, new_row)
    with path.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CANDLE_FIELDS)
        if path.stat().st_size == 0:
            writer.writeheader()
        writer.writerow(new_row)
    return True


def rewrite_candle_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    ensure_candles_dir()
    symbol = path.stem.rsplit("_", 1)[0] if "_" in path.stem else "BTCUSD"
    cleaned_by_key: dict[tuple[str, str], dict[str, str]] = {}
    for row in rows:
        try:
            date_s, time_s = candle_key(row)
            key = (date_s, time_s)
            if not date_s or not time_s:
                continue
            normalized = {
                "date": date_s,
                "time": time_s,
                "open": f"{float(row.get('open') or 0.0):.8f}",
                "high": f"{float(row.get('high') or 0.0):.8f}",
                "low": f"{float(row.get('low') or 0.0):.8f}",
                "close": f"{float(row.get('close') or 0.0):.8f}",
                "volume": candle_volume_value(row.get("volume"), row.get("tick_volume"), row.get("real_volume")),
                "atr": format_optional_float(row.get("atr"), 4),
            }
            existing = cleaned_by_key.get(key)
            if existing is None or candle_volume_score(normalized.get("volume")) > candle_volume_score(existing.get("volume")):
                cleaned_by_key[key] = normalized
        except Exception:
            continue
    cleaned = sorted(cleaned_by_key.values(), key=lambda row: (row["date"], row["time"]))
    atr_values = calculate_candle_atr_values(cleaned, symbol)
    for row, atr_value in zip(cleaned, atr_values):
        row["atr"] = format_optional_float(atr_value, 4)
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CANDLE_FIELDS)
        writer.writeheader()
        writer.writerows(cleaned)


def mt5_rates_to_candle_rows(rates: Any) -> list[dict[str, Any]]:
    frame = pd.DataFrame(rates)
    rows = []
    for row in frame.itertuples():
        local = dt.datetime.fromtimestamp(int(row.time), dt.timezone.utc).astimezone(INDIA_TZ)
        rows.append(
            {
                "date": local.date().isoformat(),
                "time": local.time().isoformat(timespec="minutes"),
                "open": row.open,
                "high": row.high,
                "low": row.low,
                "close": row.close,
                "volume": candle_volume_value(getattr(row, "tick_volume", ""), getattr(row, "real_volume", "")),
            }
        )
    return rows


def ensure_historical_btcusd_candles(months: int = 6) -> dict[str, Any]:
    path = candle_csv_path("BTCUSD", "M1")
    existing = read_candle_rows(path)
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=31 * months)
    target_start_date = start.astimezone(INDIA_TZ).date()
    existing_dates = []
    for row in existing:
        try:
            existing_dates.append(dt.date.fromisoformat(str(row.get("date"))))
        except Exception:
            pass
    missing_existing_volume = any(candle_volume_value(row.get("volume")) == "" for row in existing)
    missing_recent_volume = any(candle_volume_score(row.get("volume")) <= 0 for row in existing[-500:])
    if existing_dates and min(existing_dates) <= target_start_date + dt.timedelta(days=2) and not missing_existing_volume and not missing_recent_volume:
        rewrite_candle_rows(path, existing)
        return {"ok": True, "source": "existing_csv", "rows": len(existing), "path": str(path)}
    ok, err = mt5_connect()
    if not ok:
        rewrite_candle_rows(path, existing)
        return {"ok": False, "error": err, "rows": len(existing), "path": str(path)}
    end = dt.datetime.now(dt.timezone.utc)
    mt5.symbol_select("BTCUSD", True)
    rates = mt5.copy_rates_range("BTCUSD", mt5.TIMEFRAME_M1, start, end)
    if rates is None or len(rates) == 0:
        range_error = mt5.last_error()
        fallback_count = min(max(len(existing) + 500, 10_000), 50_000)
        rates = mt5.copy_rates_from_pos("BTCUSD", mt5.TIMEFRAME_M1, 0, fallback_count)
        if rates is None or len(rates) == 0:
            rewrite_candle_rows(path, existing)
            return {"ok": False, "error": f"No MT5 historical candles: {range_error}; fallback: {mt5.last_error()}", "rows": len(existing), "path": str(path)}
        rows = mt5_rates_to_candle_rows(rates)
        rewrite_candle_rows(path, [*existing, *rows])
        return {"ok": True, "source": "mt5_recent_fallback", "rows": len(read_candle_rows(path)), "path": str(path)}
    rows = mt5_rates_to_candle_rows(rates)
    rewrite_candle_rows(path, [*existing, *rows])
    return {"ok": True, "source": "mt5_history", "rows": len(read_candle_rows(path)), "path": str(path)}


def recent_tick_rows(path: Path) -> list[dict[str, str]]:
    # Tick fields written by append_tick_row contain no embedded line breaks.
    try:
        with path.open("rb") as file:
            end = file.seek(0, os.SEEK_END)
            offset = max(0, end - 4096)
            file.seek(offset)
            lines = file.read(end - offset).splitlines()
    except FileNotFoundError:
        return []
    # The first line is either the header or a partial record.
    return list(csv.DictReader(
        (line.decode("utf-8") for line in lines[1:][-5:]), fieldnames=TICK_FIELDS
    ))


def append_tick_row(symbol: str, tick: dict[str, Any]) -> bool:
    global last_tick_csv_key
    ensure_dirs()
    date_s, time_s = india_date_time(tick.get("time"), include_seconds=True)
    key = (date_s, time_s, symbol)
    if last_tick_csv_key == key:
        return False
    row = {
        "date": date_s,
        "time": time_s,
        "symbol": symbol,
        "bid": f"{float(tick.get('bid') or 0.0):.8f}",
        "ask": f"{float(tick.get('ask') or 0.0):.8f}",
        "last": f"{float(tick.get('last') or 0.0):.8f}" if tick.get("last") not in (None, "") else "",
        "volume": tick.get("volume") or "",
        "source_time": tick.get("time") or "",
    }
    if last_tick_csv_key is None:
        if any((row["date"], row["time"], row["symbol"]) == key for row in recent_tick_rows(TICK_CSV_FILE)):
            last_tick_csv_key = key
            return False
    with TICK_CSV_FILE.open("a", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=TICK_FIELDS)
        if TICK_CSV_FILE.stat().st_size == 0:
            writer.writeheader()
        writer.writerow(row)
    last_tick_csv_key = key
    return True


def update_tick_built_candle(symbol: str, tick: dict[str, Any]) -> None:
    date_s, time_s = india_date_time(tick.get("time"), include_seconds=False)
    price = float(tick.get("last") or tick.get("bid") or tick.get("ask") or 0.0)
    if price <= 0:
        return
    current = tick_built_candles.get(symbol)
    if current and (current["date"], current["time"]) != (date_s, time_s):
        append_candle_row(symbol, "M1", f"{current['date']}T{current['time']}:00+05:30", current["open"], current["high"], current["low"], current["close"], current.get("volume"))
        current = None
    if not current:
        tick_built_candles[symbol] = {"date": date_s, "time": time_s, "open": price, "high": price, "low": price, "close": price, "volume": candle_volume_value(tick.get("volume"))}
        return
    current["high"] = max(float(current["high"]), price)
    current["low"] = min(float(current["low"]), price)
    current["close"] = price
    tick_volume = candle_volume_value(tick.get("volume"))
    if tick_volume != "":
        current["volume"] = tick_volume


def tick_worker(symbol: str = "BTCUSD", interval_seconds: int = 1) -> None:
    symbol = normalize_market_symbol(symbol)
    while not ticks_stop_event.is_set():
        started = time.monotonic()
        try:
            ok, err = mt5_connect()
            if not ok:
                with state_lock:
                    bot_state["last_error"] = f"tick_worker_connect_failed: {err}"
                time.sleep(5)
                continue
            tick = latest_tick(symbol)
            if append_tick_row(symbol, tick):
                update_tick_built_candle(symbol, tick)
                with state_lock:
                    bot_state.setdefault("markets", {}).setdefault(symbol, {})["last_tick_logged"] = tick.get("time")
        except Exception as exc:
            with state_lock:
                bot_state["last_error"] = f"tick_worker_error: {str(exc)}"
            time.sleep(3)
        elapsed = time.monotonic() - started
        time.sleep(max(0.05, interval_seconds - elapsed))


def candle_worker(symbol: str | None = None, timeframe: str = "M1", interval_seconds: int = 60) -> None:
    sym = normalize_market_symbol(symbol or config.get("symbol") or "BTCUSD")
    tf = str(timeframe).upper()
    tf_code = TIMEFRAMES.get(tf, mt5.TIMEFRAME_M1)
    ensure_candles_dir()
    while not candles_stop_event.is_set():
        try:
            ok, err = mt5_connect()
            if not ok:
                with state_lock:
                    bot_state["last_error"] = f"mt5_connect_failed: {err}"
                time.sleep(10)
                continue
            rates = mt5.copy_rates_from_pos(sym, tf_code, 0, 2)
            if rates is None or len(rates) == 0:
                time.sleep(10)
                continue
            df = pd.DataFrame(rates)
            df["time"] = pd.to_datetime(df["time"], unit="s")
            idx = -2 if len(df) >= 2 else -1
            row = df.iloc[idx]
            time_iso = row["time"].isoformat()
            open_v = row["open"]
            high_v = row["high"]
            low_v = row["low"]
            close_v = row["close"]
            volume = candle_volume_value(
                row["tick_volume"] if "tick_volume" in row and not pd.isna(row["tick_volume"]) else None,
                row["real_volume"] if "real_volume" in row and not pd.isna(row["real_volume"]) else None,
            )
            appended = append_candle_row(sym, tf, time_iso, open_v, high_v, low_v, close_v, volume)
            if appended:
                with state_lock:
                    bot_state.setdefault("markets", {}).setdefault(sym, {})[f"last_candle_{tf}"] = time_iso
            time.sleep(interval_seconds)
        except Exception as exc:
            with state_lock:
                bot_state["last_error"] = f"candle_worker_error: {str(exc)}"
            time.sleep(5)


def start_candle_worker(symbol: str | None = None, timeframe: str = "M1", interval_seconds: int = 60) -> None:
    global candle_thread, candles_stop_event
    if candle_thread and candle_thread.is_alive():
        return
    candles_stop_event.clear()
    candle_thread = threading.Thread(target=candle_worker, args=(symbol, timeframe, interval_seconds), daemon=True)
    candle_thread.start()


def start_tick_worker(symbol: str = "BTCUSD", interval_seconds: int = 1) -> None:
    global tick_thread, ticks_stop_event
    if tick_thread and tick_thread.is_alive():
        return
    ticks_stop_event.clear()
    tick_thread = threading.Thread(target=tick_worker, args=(symbol, interval_seconds), daemon=True)
    tick_thread.start()


def stop_candle_worker() -> None:
    global candle_thread, candles_stop_event
    candles_stop_event.set()
    if candle_thread and candle_thread.is_alive():
        candle_thread.join(timeout=5)


def stop_tick_worker() -> None:
    global tick_thread, ticks_stop_event
    ticks_stop_event.set()
    if tick_thread and tick_thread.is_alive():
        tick_thread.join(timeout=5)


def rsi(series: pd.Series, period: int) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, pd.NA)
    return 100 - (100 / (1 + rs))


def tradingview_rsi(series: pd.Series, period: int) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, pd.NA)
    return 100 - (100 / (1 + rs))


def closed_candle_frame(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or len(df) <= 1:
        return df
    return df.iloc[:-1].copy()


def atr_metrics(df: pd.DataFrame, symbol: str) -> dict[str, Any]:
    atr_period = int(config.get("atr_period", 14))
    atr_min_points = atr_min_points_for(symbol)
    atr_max_points = atr_max_points_for(symbol)
    signal_df = closed_candle_frame(df)
    if signal_df is None or signal_df.empty:
        return {
            "atr": {"signal": "neutral", "value": None, "period": atr_period, "min_points": atr_min_points, "max_points": atr_max_points},
            "atr_price": None,
            "atr_points": None,
            "atr_period": atr_period,
            "atr_min_points": atr_min_points,
            "atr_max_points": atr_max_points,
            "atr_ok": False,
            "atr_reason": "waiting for closed candles",
        }

    high = signal_df["high"].astype(float)
    low = signal_df["low"].astype(float)
    close = signal_df["close"].astype(float)
    prev_close = close.shift(1)
    true_range = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    atr_series = true_range.rolling(atr_period).mean()
    last_atr_price = float(atr_series.iloc[-1]) if len(atr_series) and pd.notna(atr_series.iloc[-1]) else None

    atr_value = round(last_atr_price, 2) if last_atr_price is not None else None
    atr_ok = bool(atr_value is not None and atr_min_points <= atr_value <= atr_max_points)
    if atr_value is None:
        atr_reason = "ATR unavailable"
    elif atr_value < atr_min_points:
        atr_reason = f"ATR {atr_value:.2f} below min {atr_min_points:g}"
    elif atr_value > atr_max_points:
        atr_reason = f"ATR {atr_value:.2f} above max {atr_max_points:g}"
    else:
        atr_reason = f"ATR {atr_value:.2f} inside {atr_min_points:g}-{atr_max_points:g}"

    return {
        "atr": {"signal": "range" if atr_ok else "blocked", "value": atr_value, "period": atr_period, "min_points": atr_min_points, "max_points": atr_max_points},
        "atr_price": round(last_atr_price, 5) if last_atr_price is not None else None,
        "atr_points": atr_value,
        "atr_period": atr_period,
        "atr_min_points": atr_min_points,
        "atr_max_points": atr_max_points,
        "atr_ok": atr_ok,
        "atr_reason": atr_reason,
    }


def atr_min_points_for(symbol: str) -> float:
    sym = normalize_market_symbol(symbol)
    if sym == "BTCUSD":
        return float(config.get("atr_min_points_btc", config.get("atr_min_points", 30.0)) or 0.0)
    if sym == "XAUUSD":
        return float(config.get("atr_min_points_xau", config.get("atr_min_points", 1.5)) or 0.0)
    return float(config.get("atr_min_points", 30.0) or 0.0)


def atr_max_points_for(symbol: str) -> float:
    sym = normalize_market_symbol(symbol)
    if sym == "BTCUSD":
        return float(config.get("atr_max_points_btc", config.get("atr_max_points", 100.0)) or 0.0)
    if sym == "XAUUSD":
        return float(config.get("atr_max_points_xau", config.get("atr_max_points", 8.5)) or 0.0)
    return float(config.get("atr_max_points", 100.0) or 0.0)


def calculate_ema_signal(df: pd.DataFrame) -> dict[str, Any]:
    fast = int(config.get("fast_ema", 5))
    slow = int(config.get("slow_ema", 39))
    rsi_period = int(config.get("rsi_period", 14))
    closes = df["close"].astype(float)
    fast_ema = closes.ewm(span=fast, adjust=False).mean()
    slow_ema = closes.ewm(span=slow, adjust=False).mean()
    rsi_series = rsi(closes, rsi_period)
    last_close = float(closes.iloc[-1])
    last_fast = float(fast_ema.iloc[-1])
    last_slow = float(slow_ema.iloc[-1])
    last_rsi = float(rsi_series.iloc[-1]) if pd.notna(rsi_series.iloc[-1]) else 50.0

    ema_signal = "bullish" if last_fast > last_slow else "bearish" if last_fast < last_slow else "neutral"
    rsi_signal = (
        "bullish"
        if last_rsi >= float(config.get("rsi_buy_above", 52))
        else "bearish"
        if last_rsi <= float(config.get("rsi_sell_below", 48))
        else "neutral"
    )
    if ema_signal == "bullish" and rsi_signal in ("bullish", "neutral"):
        combined = "buy"
        reason = f"EMA {fast}>{slow}, RSI {last_rsi:.1f}"
    elif ema_signal == "bearish" and rsi_signal in ("bearish", "neutral"):
        combined = "sell"
        reason = f"EMA {fast}<{slow}, RSI {last_rsi:.1f}"
    else:
        combined = "neutral"
        reason = f"Mixed EMA/RSI, RSI {last_rsi:.1f}"
    return {
        "ema": {"signal": ema_signal, "fast": round(last_fast, 2), "slow": round(last_slow, 2)},
        "rsi": {"signal": rsi_signal, "value": round(last_rsi, 2)},
        "combined": combined,
        "reason": reason,
        "last_close": round(last_close, 2),
        "strategy": "ema",
        "strategy_label": "EMA / RSI",
    }


def calculate_zero_lag_signal(df: pd.DataFrame, symbol: str | None = None) -> dict[str, Any]:
    sym = selected_symbol_or_default(symbol)
    length = max(1, int(config.get("zero_lag_length", 70) or 70))
    multiplier = float(config.get("zero_lag_multiplier", 1.2) or 1.2)
    required_bars = max(length + 2, 5)
    if df is None or df.empty or len(df) < required_bars:
        return {
            "enabled": True,
            "symbol": sym,
            "strategy": "zero_lag",
            "strategy_label": "Zero Lag Trend",
            "signal": "neutral",
            "reason": f"Waiting for at least {required_bars} {sym} candles",
            "length": length,
            "multiplier": multiplier,
        }
    signal_df = closed_candle_frame(df)
    if signal_df is None or signal_df.empty:
        signal_df = df.copy()
    result = ZeroLagTrendSignals(length=length, multiplier=multiplier).calculate(signal_df)
    last = result.iloc[-1]
    signal = "buy" if bool(last.get("buy_signal", False)) else "sell" if bool(last.get("sell_signal", False)) else "neutral"
    trend = int(last.get("trend", 0) or 0)
    trend_label = "bullish" if trend == 1 else "bearish" if trend == -1 else "neutral"
    if signal == "buy":
        reason = f"{sym} close crossed above Zero Lag EMA while trend stayed bullish"
    elif signal == "sell":
        reason = f"{sym} close crossed below Zero Lag EMA while trend stayed bearish"
    else:
        reason = f"{sym} Zero Lag trend is {trend_label}; no fresh entry cross"
    raw_time = last.get("time", None)
    signal_time = raw_time.isoformat() if hasattr(raw_time, "isoformat") else str(raw_time) if raw_time is not None else utc_now()
    close_value = last.get("close")
    zlema_value = last.get("zlema")
    upper_value = last.get("upper_band")
    lower_value = last.get("lower_band")
    return {
        "enabled": True,
        "symbol": sym,
        "strategy": "zero_lag",
        "strategy_label": "Zero Lag Trend",
        "signal": signal,
        "reason": reason,
        "length": length,
        "multiplier": multiplier,
        "trend": trend,
        "trend_label": trend_label,
        "close": round(float(close_value), 2) if pd.notna(close_value) else None,
        "zlema": round(float(zlema_value), 2) if pd.notna(zlema_value) else None,
        "upper_band": round(float(upper_value), 2) if pd.notna(upper_value) else None,
        "lower_band": round(float(lower_value), 2) if pd.notna(lower_value) else None,
        "bullish_trend": bool(last.get("bullish_trend", False)),
        "bearish_trend": bool(last.get("bearish_trend", False)),
        "buy_signal": bool(last.get("buy_signal", False)),
        "sell_signal": bool(last.get("sell_signal", False)),
        "signal_time": signal_time,
        "notification_key": f"{sym}:zero_lag:{signal}:{signal_time}" if signal in ("buy", "sell") else "",
    }


def rsi_signal_timeframe() -> str:
    return str(config.get("rsi_signal_timeframe", config.get("xau_rsi_timeframe", "M5")) or "M5").upper()


def calculate_rsi_signal(symbol: str) -> dict[str, Any]:
    sym = selected_symbol_or_default(symbol)
    timeframe = rsi_signal_timeframe()
    period = max(1, int(config.get("rsi_signal_period", config.get("xau_rsi_period", 14)) or 14))
    oversold = float(config.get("rsi_signal_oversold", config.get("xau_rsi_oversold", 28.0)) or 28.0)
    overbought = float(config.get("rsi_signal_overbought", config.get("xau_rsi_overbought", 73.0)) or 73.0)
    count = max(period + 20, 80)
    frame = candles(sym, timeframe, count)
    signal_df = closed_candle_frame(frame)
    if signal_df is None or len(signal_df) < period + 1:
        return {
            "enabled": True,
            "symbol": sym,
            "timeframe": timeframe,
            "period": period,
            "signal": "neutral",
            "reason": f"Waiting for {timeframe} RSI candles",
            "oversold": oversold,
            "overbought": overbought,
        }
    closes = signal_df["close"].astype(float)
    rsi_series = tradingview_rsi(closes, period)
    value = float(rsi_series.iloc[-1]) if pd.notna(rsi_series.iloc[-1]) else None
    last_row = signal_df.iloc[-1]
    raw_time = last_row.get("time", None)
    signal_time = raw_time.isoformat() if hasattr(raw_time, "isoformat") else str(raw_time) if raw_time is not None else utc_now()
    if value is None:
        signal = "neutral"
        reason = f"{sym} {timeframe} RSI unavailable"
    elif value <= oversold:
        signal = "buy"
        reason = f"{sym} {timeframe} RSI oversold at {value:.2f}"
    elif value >= overbought:
        signal = "sell"
        reason = f"{sym} {timeframe} RSI overbought at {value:.2f}"
    else:
        signal = "neutral"
        reason = f"{sym} {timeframe} RSI neutral at {value:.2f}"
    return {
        "enabled": True,
        "symbol": sym,
        "timeframe": timeframe,
        "period": period,
        "signal": signal,
        "reason": reason,
        "value": round(value, 2) if value is not None else None,
        "oversold": oversold,
        "overbought": overbought,
        "signal_time": signal_time,
        "notification_key": f"{sym}:rsi:{timeframe}:{signal}:{signal_time}" if signal in ("buy", "sell") else "",
    }


def sma_source_series(frame: pd.DataFrame, source: str) -> pd.Series:
    source = str(source or "close").strip().lower()
    if source == "open":
        return frame["open"].astype(float)
    if source == "high":
        return frame["high"].astype(float)
    if source == "low":
        return frame["low"].astype(float)
    if source in ("hl2", "median"):
        return (frame["high"].astype(float) + frame["low"].astype(float)) / 2.0
    if source in ("ohlc4", "average"):
        return (
            frame["open"].astype(float)
            + frame["high"].astype(float)
            + frame["low"].astype(float)
            + frame["close"].astype(float)
        ) / 4.0
    return frame["close"].astype(float)


def sma_signal_frame(frame: pd.DataFrame, cfg: dict[str, Any]) -> pd.DataFrame:
    data = frame.copy()
    length = max(1, int(cfg.get("sma_length", 50) or 50))
    source = sma_source_series(data, str(cfg.get("sma_source", "close") or "close"))
    offset = int(cfg.get("sma_offset", 0) or 0)
    point_size = max(0.00000001, float(cfg.get("sma_point_size", 1.0) or 1.0))
    confirm_distance = max(0.0, float(cfg.get("sma_confirm_points", 0.0) or 0.0)) * point_size
    data["SMA"] = source.rolling(length, min_periods=length).mean().shift(offset)
    prev_close = data["close"].astype(float).shift(1)
    prev_sma = data["SMA"].shift(1)
    close = data["close"].astype(float)
    data["sma_confirm_distance"] = confirm_distance
    data["sma_cross_up"] = (prev_close <= prev_sma) & (close > data["SMA"])
    data["sma_cross_down"] = (prev_close >= prev_sma) & (close < data["SMA"])
    data["sma_buy_setup_active"] = False
    data["sma_sell_setup_active"] = False
    data["longSignal"] = False
    data["shortSignal"] = False

    buy_setup = False
    sell_setup = False
    buy_triggered = False
    sell_triggered = False
    for idx in data.index:
        sma_value = data.at[idx, "SMA"]
        if pd.isna(sma_value):
            continue
        candle_close = float(data.at[idx, "close"])
        crossed_up = bool(data.at[idx, "sma_cross_up"])
        crossed_down = bool(data.at[idx, "sma_cross_down"])
        if crossed_up:
            buy_setup = True
            sell_setup = False
            buy_triggered = False
            sell_triggered = False
        elif crossed_down:
            sell_setup = True
            buy_setup = False
            sell_triggered = False
            buy_triggered = False
        elif buy_setup and candle_close <= float(sma_value):
            buy_setup = False
        elif sell_setup and candle_close >= float(sma_value):
            sell_setup = False

        buy_confirm = candle_close > float(sma_value) + confirm_distance
        sell_confirm = candle_close < float(sma_value) - confirm_distance
        if buy_setup and not buy_triggered and buy_confirm:
            data.at[idx, "longSignal"] = True
            buy_triggered = True
            buy_setup = False
        elif sell_setup and not sell_triggered and sell_confirm:
            data.at[idx, "shortSignal"] = True
            sell_triggered = True
            sell_setup = False

        data.at[idx, "sma_buy_setup_active"] = buy_setup
        data.at[idx, "sma_sell_setup_active"] = sell_setup
    return data


def signal_time_value(row: pd.Series) -> str | None:
    raw_time = row.get("time")
    if raw_time is None or pd.isna(raw_time):
        return None
    if isinstance(raw_time, pd.Timestamp):
        if raw_time.tzinfo is None:
            raw_time = raw_time.tz_localize(INDIA_TZ)
        else:
            raw_time = raw_time.tz_convert(INDIA_TZ)
        return raw_time.isoformat(timespec="seconds")
    return str(raw_time)


def sma_step_status(signal_frame: pd.DataFrame, length: int, confirm_points: float) -> dict[str, Any]:
    last = signal_frame.iloc[-1]
    last_cross_up = bool(last.get("sma_cross_up", False))
    last_cross_down = bool(last.get("sma_cross_down", False))
    buy_setup_active = bool(last.get("sma_buy_setup_active", False))
    sell_setup_active = bool(last.get("sma_sell_setup_active", False))
    buy_ready = bool(last.get("longSignal", False))
    sell_ready = bool(last.get("shortSignal", False))
    buy_waiting = buy_setup_active and not buy_ready
    sell_waiting = sell_setup_active and not sell_ready
    if buy_ready:
        status = f"BUY entry ready: SMA{length} crossed and closed above confirmation"
    elif sell_ready:
        status = f"SELL entry ready: SMA{length} crossed and closed below confirmation"
    elif buy_waiting:
        status = f"SMA{length} cross over done; waiting for any candle to close above confirmation"
    elif sell_waiting:
        status = f"SMA{length} cross below done; waiting for any candle to close below confirmation"
    else:
        status = f"Waiting for price to cross above or below SMA{length}"
    return {
        "sma_step_status": status,
        "sma_buy_steps": [
            {"label": f"Price crosses above SMA{length}", "ok": last_cross_up or buy_setup_active or buy_ready},
            {"label": "Close above SMA + confirm points", "ok": buy_ready},
            {"label": "Enter BUY immediately", "ok": buy_ready},
        ],
        "sma_sell_steps": [
            {"label": f"Price crosses below SMA{length}", "ok": last_cross_down or sell_setup_active or sell_ready},
            {"label": "Close below SMA - confirm points", "ok": sell_ready},
            {"label": "Enter SELL immediately", "ok": sell_ready},
        ],
        "sma_waiting_for": "buy_confirm" if buy_waiting else "sell_confirm" if sell_waiting else "none",
        "sma_confirm_text": f"{confirm_points:g} pts",
    }


def calculate_sma_signal(df: pd.DataFrame, cfg: dict[str, Any]) -> dict[str, Any]:
    length = max(1, int(cfg.get("sma_length", 50) or 50))
    timeframe = normalize_timeframe(cfg.get("sma_timeframe") or cfg.get("candle_timeframe"), "M1")
    closed_df = df.iloc[:-1].copy() if df is not None and len(df) > 0 else df
    if closed_df is None or len(closed_df) < length + 2:
        return {
            "strategy": "sma50",
            "strategy_label": "SMA50",
            "timeframe": timeframe,
            "ema": {"signal": "neutral"},
            "rsi": {"signal": "neutral"},
            "combined": "neutral",
            "reason": f"Waiting for {length + 2} candles for SMA cross and confirmation",
            "last_close": None,
        }
    signal_frame = sma_signal_frame(closed_df, cfg)
    last = signal_frame.iloc[-1]
    sma_value = float(last["SMA"]) if pd.notna(last["SMA"]) else None
    close = float(last["close"])
    point_size = max(0.00000001, float(cfg.get("sma_point_size", 1.0) or 1.0))
    confirm_points = max(0.0, float(cfg.get("sma_confirm_points", 0.0) or 0.0))
    confirm_distance = confirm_points * point_size
    upper_confirm = sma_value + confirm_distance if sma_value is not None else None
    lower_confirm = sma_value - confirm_distance if sma_value is not None else None
    signal_open = float(last["open"])
    cross_rows = signal_frame[
        signal_frame["sma_cross_up"].fillna(False) | signal_frame["sma_cross_down"].fillna(False)
    ]
    cross_row = cross_rows.iloc[-1] if not cross_rows.empty else None
    cross_side = None
    if cross_row is not None:
        if bool(cross_row.get("sma_cross_up", False)):
            cross_side = "buy"
        elif bool(cross_row.get("sma_cross_down", False)):
            cross_side = "sell"
    step_status = sma_step_status(signal_frame, length, confirm_points)
    if bool(last.get("longSignal", False)):
        combined = "buy"
        reason = f"SMA{length} crossed above; candle closed above SMA + {confirm_points:g} pts"
    elif bool(last.get("shortSignal", False)):
        combined = "sell"
        reason = f"SMA{length} crossed below; candle closed below SMA - {confirm_points:g} pts"
    else:
        combined = "neutral"
        reason = f"No SMA{length} setup confirmation beyond {confirm_points:g} pts"
    return {
        "strategy": "sma50",
        "strategy_label": "SMA50",
        "timeframe": timeframe,
        "ema": {"signal": "neutral"},
        "rsi": {"signal": "neutral"},
        "combined": combined,
        "reason": reason,
        "last_close": round(close, 2),
        "sma": round(sma_value, 2) if sma_value is not None else None,
        "sma_length": length,
        "sma_confirm_points": confirm_points,
        "sma_upper_confirm": round(upper_confirm, 2) if upper_confirm is not None else None,
        "sma_lower_confirm": round(lower_confirm, 2) if lower_confirm is not None else None,
        "signal_candle_time": signal_time_value(last),
        "cross_candle_time": signal_time_value(cross_row) if cross_row is not None else None,
        "sma_cross_side": cross_side,
        "signal_open": round(signal_open, 2),
        "signal_close": round(close, 2),
        "signal_sma": round(sma_value, 2) if sma_value is not None else None,
        "signal_upper_confirm": round(upper_confirm, 2) if upper_confirm is not None else None,
        "signal_lower_confirm": round(lower_confirm, 2) if lower_confirm is not None else None,
        "signal_reason": reason,
        **step_status,
    }


def sma_rsi_reversal_state(symbol: str) -> dict[str, Any]:
    sym = selected_symbol_or_default(symbol)
    with state_lock:
        states = bot_state.setdefault("sma_rsi_reversal_state", {})
        state = states.setdefault(
            sym,
            {
                "rsiBuyReady": False,
                "rsiSellReady": False,
                "last_buy_cross_time": None,
                "last_sell_cross_time": None,
                "last_signal_time": None,
            },
        )
        return dict(state)


def update_sma_rsi_reversal_state(symbol: str, updates: dict[str, Any]) -> dict[str, Any]:
    sym = selected_symbol_or_default(symbol)
    with state_lock:
        states = bot_state.setdefault("sma_rsi_reversal_state", {})
        state = states.setdefault(
            sym,
            {
                "rsiBuyReady": False,
                "rsiSellReady": False,
                "last_buy_cross_time": None,
                "last_sell_cross_time": None,
                "last_signal_time": None,
            },
        )
        state.update(updates)
        return dict(state)


def log_sma_rsi_transition(symbol: str, message: str, **details: Any) -> None:
    detail_text = " ".join(f"{key}={value}" for key, value in details.items() if value is not None)
    suffix = f" | {detail_text}" if detail_text else ""
    app.logger.info("[SMA RSI] %s %s%s", selected_symbol_or_default(symbol), message, suffix)


def calculate_sma_rsi_reversal_signal(df: pd.DataFrame, cfg: dict[str, Any], symbol: str | None = None) -> dict[str, Any]:
    sym = selected_symbol_or_default(symbol)
    period = max(1, int(cfg.get("sma_rsi_period", 30) or 30))
    oversold = float(cfg.get("sma_rsi_oversold", 26.0) or 26.0)
    overbought = float(cfg.get("sma_rsi_overbought", 72.0) or 72.0)
    state = sma_rsi_reversal_state(sym)
    base = {
        "strategy": "sma50",
        "strategy_label": "SMA50 + RSI",
        "signal_source": "rsi",
        "combined": "neutral",
        "reason": f"RSI reversal waiting for {period + 2} closed candles",
        "rsi": {"signal": "neutral"},
        "sma_rsi_period": period,
        "sma_rsi_oversold": oversold,
        "sma_rsi_overbought": overbought,
        "rsiBuyReady": bool(state.get("rsiBuyReady", False)),
        "rsiSellReady": bool(state.get("rsiSellReady", False)),
    }
    closed_df = df.iloc[:-1].copy() if df is not None and len(df) > 0 else df
    if closed_df is None or len(closed_df) < period + 2:
        return base

    closes = closed_df["close"].astype(float)
    rsi_series = tradingview_rsi(closes, period)
    if len(rsi_series) < 2 or pd.isna(rsi_series.iloc[-1]) or pd.isna(rsi_series.iloc[-2]):
        base["reason"] = "RSI reversal waiting for RSI value"
        return base

    last = closed_df.iloc[-1]
    prev_rsi = float(rsi_series.iloc[-2])
    current_rsi = float(rsi_series.iloc[-1])
    candle_time = signal_time_value(last) or utc_now()
    candle_open = float(last["open"])
    candle_close = float(last["close"])
    bullish = candle_close > candle_open
    bearish = candle_close < candle_open
    updates: dict[str, Any] = {}
    buy_crossed = prev_rsi >= oversold and current_rsi < oversold
    sell_crossed = prev_rsi <= overbought and current_rsi > overbought

    if (state.get("rsiBuyReady") or state.get("rsiSellReady")) and not buy_crossed and not sell_crossed:
        log_sma_rsi_transition(
            sym,
            "State reset: stale RSI ready flag found without a fresh threshold cross",
            candle_time=candle_time,
            previous_rsi=f"{prev_rsi:.2f}",
            current_rsi=f"{current_rsi:.2f}",
            rsiBuyReady=state.get("rsiBuyReady"),
            rsiSellReady=state.get("rsiSellReady"),
        )
        state["rsiBuyReady"] = False
        state["rsiSellReady"] = False
        updates.update({"rsiBuyReady": False, "rsiSellReady": False})

    if buy_crossed and not state.get("rsiBuyReady") and not state.get("rsiSellReady") and state.get("last_buy_cross_time") != candle_time:
        state["rsiBuyReady"] = True
        updates.update({"rsiBuyReady": True, "last_buy_cross_time": candle_time})
        log_sma_rsi_transition(
            sym,
            f"RSI crossed below {oversold:g} -> rsiBuyReady = true",
            candle_time=candle_time,
            previous_rsi=f"{prev_rsi:.2f}",
            current_rsi=f"{current_rsi:.2f}",
        )
    if sell_crossed and not state.get("rsiBuyReady") and not state.get("rsiSellReady") and state.get("last_sell_cross_time") != candle_time:
        state["rsiSellReady"] = True
        updates.update({"rsiSellReady": True, "last_sell_cross_time": candle_time})
        log_sma_rsi_transition(
            sym,
            f"RSI crossed above {overbought:g} -> rsiSellReady = true",
            candle_time=candle_time,
            previous_rsi=f"{prev_rsi:.2f}",
            current_rsi=f"{current_rsi:.2f}",
        )

    combined = "neutral"
    reason = f"RSI reversal armed: RSI {current_rsi:.2f}"
    if bool(state.get("rsiBuyReady", False)) and bullish and state.get("last_signal_time") != candle_time:
        combined = "buy"
        reason = f"RSI crossed below {oversold:g}; first bullish candle closed"
        log_sma_rsi_transition(sym, "Confirmation candle detected", side="BUY", candle_time=candle_time)
    elif bool(state.get("rsiSellReady", False)) and bearish and state.get("last_signal_time") != candle_time:
        combined = "sell"
        reason = f"RSI crossed above {overbought:g}; first bearish candle closed"
        log_sma_rsi_transition(sym, "Confirmation candle detected", side="SELL", candle_time=candle_time)
    elif not bool(state.get("rsiBuyReady", False)) and not bool(state.get("rsiSellReady", False)):
        reason = f"RSI reversal neutral at {current_rsi:.2f}"
    elif bool(state.get("rsiBuyReady", False)) or bool(state.get("rsiSellReady", False)):
        log_sma_rsi_transition(
            sym,
            "State reset: first confirmation candle did not match armed RSI side",
            candle_time=candle_time,
            bullish=bullish,
            bearish=bearish,
            rsiBuyReady=state.get("rsiBuyReady"),
            rsiSellReady=state.get("rsiSellReady"),
        )
        state["rsiBuyReady"] = False
        state["rsiSellReady"] = False
        updates.update({"rsiBuyReady": False, "rsiSellReady": False})
        reason = f"RSI reversal reset after first confirmation candle at {current_rsi:.2f}"

    if updates:
        state = update_sma_rsi_reversal_state(sym, updates)

    base.update(
        {
            "combined": combined,
            "reason": reason,
            "signal_reason": reason,
            "signal_candle_time": candle_time,
            "signal_open": round(candle_open, 2),
            "signal_close": round(candle_close, 2),
            "rsi": {
                "signal": combined,
                "value": round(current_rsi, 2),
                "previous": round(prev_rsi, 2),
                "oversold": oversold,
                "overbought": overbought,
            },
            "sma_rsi_value": round(current_rsi, 2),
            "sma_rsi_previous": round(prev_rsi, 2),
            "rsiBuyReady": bool(state.get("rsiBuyReady", False)),
            "rsiSellReady": bool(state.get("rsiSellReady", False)),
        }
    )
    return base


def mark_sma_rsi_signal_consumed(signal: dict[str, Any], symbol: str) -> None:
    if signal.get("signal_source") != "rsi" or signal.get("combined") not in ("buy", "sell"):
        return
    candle_time = signal.get("signal_candle_time")
    updates = {"last_signal_time": candle_time}
    if signal.get("combined") == "buy":
        updates["rsiBuyReady"] = False
    else:
        updates["rsiSellReady"] = False
    log_sma_rsi_transition(symbol, "Trade executed; state reset", side=signal.get("combined"), candle_time=candle_time)
    update_sma_rsi_reversal_state(symbol, updates)


def signal_sort_time(signal: dict[str, Any]) -> pd.Timestamp:
    raw_time = signal.get("signal_candle_time") or signal.get("candle_time") or signal.get("time")
    timestamp = pd.to_datetime(raw_time, errors="coerce")
    if pd.isna(timestamp):
        return pd.Timestamp.min.tz_localize("UTC")
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize(INDIA_TZ)
    return timestamp.tz_convert("UTC")


def combine_sma_and_rsi_signals(sma_signal: dict[str, Any], rsi_signal: dict[str, Any]) -> dict[str, Any]:
    sma_valid = sma_signal.get("combined") in ("buy", "sell")
    rsi_valid = rsi_signal.get("combined") in ("buy", "sell")
    chosen = sma_signal
    if rsi_valid and not sma_valid:
        chosen = rsi_signal
    signal = dict(chosen)
    signal["strategy"] = "sma50"
    signal["strategy_label"] = "SMA50 + RSI"
    signal["sma_signal"] = sma_signal
    signal["rsi_reversal"] = rsi_signal
    signal.setdefault("signal_source", "sma")
    for key in ("sma", "sma_length", "sma_confirm_points", "sma_upper_confirm", "sma_lower_confirm", "signal_sma", "signal_upper_confirm", "signal_lower_confirm"):
        if signal.get(key) is None and sma_signal.get(key) is not None:
            signal[key] = sma_signal.get(key)
    return signal


def parse_session_minutes(value: Any, default: str) -> int:
    text = str(value or default).strip().lower().replace(".", ":")
    parsed = pd.to_datetime(text, errors="coerce")
    if not pd.isna(parsed):
        return int(parsed.hour) * 60 + int(parsed.minute)
    parts = text.replace("am", "").replace("pm", "").split(":", 1)
    try:
        hour = int(parts[0]) % 24
        minute = int(parts[1]) if len(parts) > 1 else 0
    except (TypeError, ValueError):
        hour, minute = [int(part) for part in default.split(":", 1)]
    if "pm" in text and hour < 12:
        hour += 12
    if "am" in text and hour == 12:
        hour = 0
    return (hour % 24) * 60 + max(0, min(59, minute))


def format_session_minutes(minutes: int) -> str:
    minutes = int(minutes) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def session_minutes_allows(current: int, start: int, end: int) -> bool:
    if start == end:
        return True
    if start < end:
        return start <= current < end
    return current >= start or current < end


def sanitize_sma_blocked_entry_hours(value: Any) -> list[dict[str, Any]]:
    defaults = DEFAULT_CONFIG.get("sma_blocked_entry_hours_ist", [])
    rows = value if isinstance(value, list) else []
    sanitized: list[dict[str, Any]] = []
    for index in range(7):
        has_row = index < len(rows) and isinstance(rows[index], dict)
        row = rows[index] if has_row else {}
        fallback = defaults[index] if index < len(defaults) and isinstance(defaults[index], dict) else {}
        label = str(row.get("label") or fallback.get("label") or f"Block {index + 1}")[:40]
        start = format_session_minutes(parse_session_minutes(row.get("start"), str(fallback.get("start") or "00:00")))
        end = format_session_minutes(parse_session_minutes(row.get("end"), str(fallback.get("end") or "00:00")))
        sanitized.append(
            {
                "enabled": bool(row.get("enabled", False)) if has_row else False,
                "label": label,
                "start": start,
                "end": end,
            }
        )
    return sanitized


def sma_session_timezone() -> dt.tzinfo:
    raw = str(config.get("sma_session_timezone", "UTC") or "UTC").strip()
    if raw == "Exchange Server":
        try:
            offset_hours = float(config.get("mt5_server_utc_offset_hours", 3) or 3)
        except (TypeError, ValueError):
            offset_hours = 3.0
        return dt.timezone(dt.timedelta(hours=offset_hours))
    zone_name = SMA_SESSION_TIMEZONES.get(raw, raw)
    try:
        return ZoneInfo(zone_name)
    except Exception:
        return ZoneInfo("UTC")


def timeframe_minutes(value: Any) -> int:
    tf = normalize_timeframe(value, "M1")
    if tf.startswith("M"):
        try:
            return max(1, int(tf[1:]))
        except ValueError:
            return 1
    if tf.startswith("H"):
        try:
            return max(1, int(tf[1:]) * 60)
        except ValueError:
            return 60
    return 1


def sma_signal_entry_time(signal: dict[str, Any]) -> dt.datetime:
    raw_time = signal.get("signal_candle_time") or signal.get("candle_time") or signal.get("time")
    timestamp = pd.to_datetime(raw_time, errors="coerce")
    if pd.isna(timestamp):
        base_time = dt.datetime.now(dt.timezone.utc).astimezone(INDIA_TZ)
    else:
        if timestamp.tzinfo is None:
            timestamp = timestamp.tz_localize(INDIA_TZ)
        else:
            timestamp = timestamp.tz_convert(INDIA_TZ)
        base_time = timestamp.to_pydatetime()
    tf = signal.get("timeframe") or signal.get("sma_timeframe") or config.get("sma_timeframe") or config.get("candle_timeframe")
    return base_time + dt.timedelta(minutes=timeframe_minutes(tf))


def sma_session_allows(signal: dict[str, Any]) -> tuple[bool, str | None, str]:
    session_tz = sma_session_timezone()
    local_time = dt.datetime.now().astimezone().astimezone(session_tz)
    current_minutes = int(local_time.hour) * 60 + int(local_time.minute)
    current_label = format_session_minutes(current_minutes)
    if not bool(config.get("sma_session_filter_enabled", True)):
        return True, current_label, "disabled"
    zone_label = str(config.get("sma_session_timezone", "UTC") or "UTC")
    blocked_hour_rows = sanitize_sma_blocked_entry_hours(config.get("sma_blocked_entry_hours_ist"))
    config["sma_blocked_entry_hours_ist"] = blocked_hour_rows
    blocked_hour_labels: list[str] = []
    for row in blocked_hour_rows:
        if not bool(row.get("enabled", False)):
            continue
        start = parse_session_minutes(row.get("start"), "00:00")
        end = parse_session_minutes(row.get("end"), "00:00")
        if start == end:
            continue
        blocked_label = f"{row.get('label') or 'Block'} {format_session_minutes(start)}-{format_session_minutes(end)}"
        blocked_hour_labels.append(blocked_label)
        if session_minutes_allows(current_minutes, start, end):
            return False, current_label, f"{zone_label} {current_label}, inside blocked hour {blocked_label}"
    if blocked_hour_labels:
        return True, current_label, f"{zone_label} {current_label}, outside blocked hours: {', '.join(blocked_hour_labels)}"

    session_zones = (
        ("New York", "sma_new_york_session_start", "sma_new_york_session_end"),
        ("Asian", "sma_asian_session_start", "sma_asian_session_end"),
        ("London", "sma_london_session_start", "sma_london_session_end"),
    )
    blocked_labels: list[str] = []
    disabled_labels: list[str] = []
    for name, start_key, end_key in session_zones:
        start = parse_session_minutes(config.get(start_key), "00:00")
        end = parse_session_minutes(config.get(end_key), "00:00")
        start_label = format_session_minutes(start)
        end_label = format_session_minutes(end)
        if start == end:
            disabled_labels.append(f"{name} disabled")
            continue
        blocked_label = f"{name} {start_label}-{end_label}"
        blocked_labels.append(blocked_label)
        if session_minutes_allows(current_minutes, start, end):
            return False, current_label, f"{zone_label} {current_label}, inside no-trade zone {blocked_label}"
    if blocked_labels:
        return True, current_label, f"{zone_label} {current_label}, outside no-trade zones: {', '.join(blocked_labels)}"

    # Backward compatibility for older config files that only have one window.
    if config.get("sma_session_start") is not None or config.get("sma_session_end") is not None:
        start = parse_session_minutes(config.get("sma_session_start"), "00:00")
        end = parse_session_minutes(config.get("sma_session_end"), "00:00")
        start_label = format_session_minutes(start)
        end_label = format_session_minutes(end)
        if start == end:
            return True, current_label, f"{zone_label} {current_label}, no SMA50 no-trade zones"
        blocked = session_minutes_allows(current_minutes, start, end)
        return (not blocked), current_label, (
            f"{zone_label} {current_label}, "
            + (f"inside no-trade zone {start_label}-{end_label}" if blocked else f"outside no-trade zone {start_label}-{end_label}")
        )
    return True, current_label, f"{zone_label} {current_label}, no SMA50 no-trade zones"


def sma_current_session_status() -> dict[str, Any]:
    if not bool(config.get("sma_session_filter_enabled", True)):
        return {
            "current_session_gate": "open",
            "current_session_time": None,
            "current_session_reason": "disabled",
        }
    session_tz = sma_session_timezone()
    local_time = dt.datetime.now().astimezone().astimezone(session_tz)
    current_minutes = int(local_time.hour) * 60 + int(local_time.minute)
    current_label = format_session_minutes(current_minutes)
    zone_label = str(config.get("sma_session_timezone", "UTC") or "UTC")
    blocked_hour_rows = sanitize_sma_blocked_entry_hours(config.get("sma_blocked_entry_hours_ist"))
    config["sma_blocked_entry_hours_ist"] = blocked_hour_rows
    blocked_hour_labels: list[str] = []
    for row in blocked_hour_rows:
        if not bool(row.get("enabled", False)):
            continue
        start = parse_session_minutes(row.get("start"), "00:00")
        end = parse_session_minutes(row.get("end"), "00:00")
        if start == end:
            continue
        blocked_label = f"{row.get('label') or 'Block'} {format_session_minutes(start)}-{format_session_minutes(end)}"
        blocked_hour_labels.append(blocked_label)
        if session_minutes_allows(current_minutes, start, end):
            reason = f"{zone_label} {current_label}, inside blocked hour {blocked_label}"
            return {
                "current_session_gate": "blocked",
                "current_session_time": current_label,
                "current_session_reason": reason,
                "current_timing_blocked_message": f"SMA50 blocked time active: {reason}",
            }
    reason = f"{zone_label} {current_label}, outside blocked hours: {', '.join(blocked_hour_labels)}" if blocked_hour_labels else f"{zone_label} {current_label}, no SMA50 blocked hours"
    return {
        "current_session_gate": "open",
        "current_session_time": current_label,
        "current_session_reason": reason,
    }


def matching_entry_for_exit(exit_trade: dict[str, Any]) -> dict[str, Any] | None:
    pos_key = trade_position_key(exit_trade)
    if not pos_key:
        return None
    matches = [
        trade
        for trade in trade_log
        if trade.get("event") == "ENTRY" and trade_position_key(trade) == pos_key
    ]
    if not matches:
        return None
    matches.sort(key=lambda trade: to_india_datetime(journal_time_for_trade(trade)))
    return matches[-1]


def trade_is_stop_loss_exit(trade: dict[str, Any]) -> bool:
    if str(trade.get("event", "")).upper() != "EXIT":
        return False
    reason = str(trade.get("exit_reason") or "").lower()
    if "stop" in reason or reason == "sl":
        return True
    broker_result = trade.get("broker_result")
    if isinstance(broker_result, dict):
        deals = broker_result.get("history_deals")
        if isinstance(deals, list):
            comments = " ".join(str(raw.get("comment") or "").lower() for raw in deals if isinstance(raw, dict))
            if "[sl" in comments or "sl " in comments:
                return True
    entry_trade = matching_entry_for_exit(trade) or {}
    fixed_sl = (
        number_value(trade.get("fixed_stop_loss"))
        or number_value(entry_trade.get("fixed_stop_loss"))
        or number_value(entry_trade.get("stop_loss"))
        or number_value(trade.get("stop_loss"))
    )
    exit_price = number_value(trade.get("exit")) or number_value(trade.get("exit_price"))
    if fixed_sl is None or exit_price is None:
        return False
    point_size = max(0.00000001, float(config.get("sma_point_size", 1.0) or 1.0))
    return abs(exit_price - fixed_sl) <= max(point_size, 1.0)


def daily_stop_loss_status(now: dt.datetime | None = None) -> dict[str, Any]:
    current_time = to_india_datetime(now or india_now())
    loss_total = 0.0
    for trade in trade_log:
        if not trade_is_stop_loss_exit(trade):
            continue
        trade_time = journal_time_for_trade(trade)
        if not trade_time:
            continue
        try:
            if to_india_datetime(trade_time).date() != current_time.date():
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        pnl = number_value(trade.get("pnl"))
        if pnl is not None and pnl < 0:
            loss_total += abs(pnl)
    limit = max(0.0, float(config.get("daily_stop_loss_limit_usd", 50.0) or 0.0))
    return {
        "date": current_time.date().isoformat(),
        "loss_usd": round(loss_total, 2),
        "limit_usd": limit,
        "blocked": limit > 0 and loss_total >= limit,
    }


def enforce_daily_stop_loss_limit() -> None:
    status = daily_stop_loss_status()
    if status["blocked"]:
        raise RuntimeError(
            f"Daily stop-loss limit reached: ${status['loss_usd']:.2f} / "
            f"${status['limit_usd']:.2f}; trading resumes at 12:00 AM IST"
        )


def latest_stop_loss_exit(symbol: str) -> dict[str, Any] | None:
    symbol = normalize_market_symbol(symbol)
    exits = [
        trade
        for trade in trade_log
        if normalize_market_symbol(trade.get("symbol")) == symbol
        and trade_is_stop_loss_exit(trade)
        and trade_is_loss_cooldown_exit(trade)
    ]
    if not exits:
        return None
    exits.sort(key=lambda trade: to_india_datetime(journal_time_for_trade(trade)))
    return exits[-1]


def trade_is_loss_cooldown_exit(trade: dict[str, Any]) -> bool:
    pnl = number_value(trade.get("pnl"))
    if pnl is None:
        pnl = number_value(trade.get("net_pnl"))
    return pnl is None or pnl < 0


def sma_cooldown_status(symbol: str) -> dict[str, Any]:
    cooldown_minutes = max(0.0, float(config.get("sma_post_sl_cooldown_minutes", 0) or 0))
    base_status: dict[str, Any] = {
        "cooldown_gate": "open",
        "cooldown_minutes": cooldown_minutes,
        "cooldown_remaining_seconds": 0,
        "cooldown_remaining_minutes": 0.0,
        "cooldown_message": "",
        "cooldown_until": None,
        "last_sl_time": None,
        "sma_cooldown": {
            "active": False,
            "minutes": cooldown_minutes,
            "remaining_seconds": 0,
            "remaining_minutes": 0.0,
            "until": None,
            "message": "",
        },
    }
    if cooldown_minutes <= 0:
        return base_status
    last_exit = latest_stop_loss_exit(symbol)
    if not last_exit:
        return base_status
    exit_time = to_india_datetime(journal_time_for_trade(last_exit))
    base_status["last_sl_time"] = exit_time.isoformat(timespec="seconds")
    elapsed_minutes = max(0.0, (india_now() - exit_time).total_seconds() / 60.0)
    if elapsed_minutes >= cooldown_minutes:
        return base_status

    remaining_seconds = int(max(0.0, (cooldown_minutes * 60.0) - ((india_now() - exit_time).total_seconds())))
    minutes, seconds = divmod(remaining_seconds, 60)
    cooldown_until = exit_time + dt.timedelta(minutes=cooldown_minutes)
    message = f"SMA50 cooldown after SL: wait {minutes:02d}:{seconds:02d}"
    base_status.update(
        {
            "cooldown_gate": "blocked",
            "cooldown_remaining_seconds": remaining_seconds,
            "cooldown_remaining_minutes": round(remaining_seconds / 60.0, 2),
            "cooldown_message": message,
            "cooldown_until": cooldown_until.isoformat(timespec="seconds"),
            "sma_cooldown": {
                "active": True,
                "minutes": cooldown_minutes,
                "remaining_seconds": remaining_seconds,
                "remaining_minutes": round(remaining_seconds / 60.0, 2),
                "until": cooldown_until.isoformat(timespec="seconds"),
                "message": message,
            },
        }
    )
    return base_status


def sma_cooldown_block(signal: dict[str, Any], symbol: str) -> str | None:
    status = sma_cooldown_status(symbol)
    return status.get("cooldown_message") if status.get("cooldown_gate") == "blocked" else None


def apply_sma_trade_guards(signal: dict[str, Any], df: pd.DataFrame, symbol: str | None) -> dict[str, Any]:
    symbol = selected_symbol_or_default(symbol)
    cooldown_status = sma_cooldown_status(symbol)
    signal.update(cooldown_status)
    if signal.get("combined") not in ("buy", "sell"):
        return signal
    block_reason = cooldown_status.get("cooldown_message") if cooldown_status.get("cooldown_gate") == "blocked" else None
    if not block_reason:
        signal["trade_gate"] = "open"
        return signal
    signal["trade_gate"] = "blocked"
    signal["trade_blocked_message"] = block_reason
    signal["raw_combined"] = signal.get("combined", "neutral")
    signal["combined"] = "neutral"
    signal["reason"] = block_reason
    return signal


def kattyy_session_allows(signal: dict[str, Any]) -> tuple[bool, str | None, str]:
    if not bool(config.get("kattyy_session_filter_enabled", False)):
        return True, None, "disabled"
    raw_time = signal.get("signal_candle_time")
    if not raw_time:
        return False, None, "missing signal candle time"
    timestamp = pd.to_datetime(raw_time, errors="coerce")
    if pd.isna(timestamp):
        return False, None, "invalid signal candle time"
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize(INDIA_TZ)
    local_time = timestamp.tz_convert(INDIA_TZ)
    current_minutes = int(local_time.hour) * 60 + int(local_time.minute)
    if config.get("kattyy_session_ist_start") or config.get("kattyy_session_ist_end"):
        start = parse_session_minutes(config.get("kattyy_session_ist_start"), "07:00")
        end = parse_session_minutes(config.get("kattyy_session_ist_end"), "01:00")
        allowed = session_minutes_allows(current_minutes, start, end)
        current_label = format_session_minutes(current_minutes)
        return allowed, current_label, f"IST {current_label}, allowed {format_session_minutes(start)}-{format_session_minutes(end)}"
    start = (int(config.get("kattyy_session_utc_start", 0) or 0) % 24) * 60
    end = (int(config.get("kattyy_session_utc_end", 24) or 24) % 24) * 60
    utc_time = timestamp.tz_convert("UTC")
    utc_minutes = int(utc_time.hour) * 60 + int(utc_time.minute)
    allowed = session_minutes_allows(utc_minutes, start, end)
    current_label = format_session_minutes(utc_minutes)
    return allowed, current_label, f"UTC {current_label}, allowed {format_session_minutes(start)}-{format_session_minutes(end)}"


def calculate_signal(df: pd.DataFrame, symbol: str | None = None) -> dict[str, Any]:
    strategy_mode = str(config.get("strategy_mode", "ema")).lower()
    if strategy_mode == "kattyy":
        signal = kattyy_strategy.calculate_signal(df, config)
        if signal.get("combined") in ("buy", "sell"):
            session_ok, session_time, session_reason = kattyy_session_allows(signal)
            signal["session_gate"] = "open" if session_ok else "blocked"
            signal["signal_session_time"] = session_time
            if not session_ok:
                signal["raw_combined"] = signal.get("combined", "neutral")
                signal["combined"] = "neutral"
                signal["reason"] = f"Kattyy session filter blocked: {session_reason}"
        if signal.get("combined") in ("buy", "sell") and bool(config.get("kattyy_volume_filter_enabled", False)):
            closed = df.iloc[:-1].copy() if df is not None and len(df) > 1 else df
            window = max(1, int(config.get("kattyy_volume_filter_window", 10) or 10))
            multiplier = max(0.0, float(config.get("kattyy_volume_filter_multiplier", 2.0) or 2.0))
            volume_col = "volume" if closed is not None and "volume" in closed.columns else "tick_volume" if closed is not None and "tick_volume" in closed.columns else "real_volume" if closed is not None and "real_volume" in closed.columns else None
            if closed is None or len(closed) < window or volume_col is None:
                signal["raw_combined"] = signal.get("combined", "neutral")
                signal["combined"] = "neutral"
                signal["reason"] = f"Kattyy volume filter waiting for {window} closed volume bars"
                signal["volume_gate"] = "blocked"
            else:
                volume = pd.to_numeric(closed[volume_col], errors="coerce").fillna(0.0)
                current_volume = float(volume.iloc[-1])
                baseline = volume.iloc[:-1].tail(window)
                if len(baseline) < window:
                    signal["raw_combined"] = signal.get("combined", "neutral")
                    signal["combined"] = "neutral"
                    signal["reason"] = f"Kattyy volume filter waiting for {window} prior volume bars"
                    signal["volume_gate"] = "blocked"
                    return signal
                average_volume = float(baseline.mean())
                required_volume = multiplier * average_volume
                signal["volume_gate"] = "open" if current_volume >= required_volume else "blocked"
                signal["current_volume"] = round(current_volume, 2)
                signal["average_volume"] = round(average_volume, 2)
                signal["required_volume"] = round(required_volume, 2)
                signal["volume_ratio"] = round(current_volume / average_volume, 2) if average_volume > 0 else None
                if current_volume < required_volume:
                    signal["raw_combined"] = signal.get("combined", "neutral")
                    signal["combined"] = "neutral"
                    signal["reason"] = f"Kattyy volume filter blocked: {current_volume:.0f} < {multiplier:g}x prior avg{window} {average_volume:.0f}"
    elif strategy_mode == "adaptive_supertrend":
        signal = adaptive_supertrend_strategy.calculate_signal(df, config)
    elif strategy_mode == "codex":
        signal = codex_strategy.calculate_signal(df, config)
    elif strategy_mode == "sma50":
        sma_signal = calculate_sma_signal(df, config)
        rsi_reversal_signal = calculate_sma_rsi_reversal_signal(df, config, symbol)
        signal = combine_sma_and_rsi_signals(sma_signal, rsi_reversal_signal)
        signal.update(sma_current_session_status())
        session_ok, session_time, session_reason = sma_session_allows(signal)
        signal["session_gate"] = "open" if session_ok else "blocked"
        signal["signal_session_time"] = session_time
        signal["session_reason"] = session_reason
        if not session_ok:
            signal["timing_blocked_message"] = f"SMA50 trade time blocked: {session_reason}"
        if signal.get("combined") in ("buy", "sell") and not session_ok:
            signal["raw_combined"] = signal.get("combined", "neutral")
            signal["combined"] = "neutral"
            signal["reason"] = signal["timing_blocked_message"]
        signal = apply_sma_trade_guards(signal, df, symbol)
    elif strategy_mode == "liquidity_sweep":
        signal = liquidity_sweep_strategy.calculate_signal(df, config, selected_symbol_or_default(symbol))
    elif strategy_mode == "ml":
        signal = {
            "strategy": "ml",
            "strategy_label": "Machine Learning",
            "ema": {"signal": "neutral"},
            "rsi": {"signal": "neutral"},
            "combined": "neutral",
            "reason": "Machine learning strategy selected",
            "last_close": round(float(df["close"].iloc[-1]), 2) if df is not None and not df.empty else None,
        }
    else:
        signal = calculate_ema_signal(df)

    atr_data = atr_metrics(df, selected_symbol_or_default(symbol))
    signal.update(atr_data)
    if strategy_mode == "liquidity_sweep":
        signal["atr_gate"] = "not_used"
        signal["atr_ok"] = True
    elif not signal.get("atr_ok", False):
        raw_combined = signal.get("combined", "neutral")
        signal["raw_combined"] = raw_combined
        signal["combined"] = "neutral"
        signal["reason"] = f"{signal.get('atr_reason', 'ATR unavailable')}; waiting"
        signal["atr_gate"] = "blocked"
    else:
        signal["atr_gate"] = "open"
    zero_lag_symbol = selected_symbol_or_default(symbol)
    try:
        signal["zero_lag"] = calculate_zero_lag_signal(df, zero_lag_symbol)
    except Exception as exc:
        signal["zero_lag"] = {
            "enabled": True,
            "symbol": zero_lag_symbol,
            "strategy": "zero_lag",
            "strategy_label": "Zero Lag Trend",
            "signal": "neutral",
            "reason": f"Zero Lag unavailable: {exc}",
        }
    try:
        signal["zero_lag"]["rsi_m5"] = calculate_rsi_signal(zero_lag_symbol)
    except Exception as exc:
        signal["zero_lag"]["rsi_m5"] = {
            "enabled": True,
            "symbol": zero_lag_symbol,
            "timeframe": rsi_signal_timeframe(),
            "signal": "neutral",
            "reason": f"{zero_lag_symbol} RSI unavailable: {exc}",
        }
    return signal


def symbol_price_digits(symbol: str) -> int:
    symbol_info = mt5.symbol_info(symbol)
    digits = getattr(symbol_info, "digits", None) if symbol_info else None
    try:
        return max(0, int(digits))
    except (TypeError, ValueError):
        return 2


def round_symbol_price(symbol: str, price: float) -> float:
    return round(float(price), symbol_price_digits(symbol))


def initial_stop_floor(symbol: str) -> float:
    symbol_info = mt5.symbol_info(symbol)
    point = float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else 0.0
    if point <= 0:
        point = 0.01
    stop_level = float(getattr(symbol_info, "trade_stops_level", 0) or 0.0) if symbol_info else 0.0
    freeze_level = float(getattr(symbol_info, "trade_freeze_level", 0) or 0.0) if symbol_info else 0.0
    spread = 0.0
    tick = mt5.symbol_info_tick(symbol)
    if tick and float(getattr(tick, "ask", 0.0) or 0.0) > 0 and float(getattr(tick, "bid", 0.0) or 0.0) > 0:
        spread = abs(float(tick.ask) - float(tick.bid))
    return max(point, stop_level * point, freeze_level * point, spread * 2.0) + (point * 10.0)


def sl_tp(side: str, entry: float, symbol: str | None = None, tick: dict[str, Any] | None = None) -> tuple[float, float]:
    symbol = selected_symbol_or_default(symbol)
    if str(config.get("strategy_mode", "")).lower() == "liquidity_sweep":
        sl_distance = max(0.0, float(config.get("liquidity_sl_distance", 120.0) or 0.0))
        tp_distance = max(0.0, float(config.get("liquidity_tp_distance", 450.0) or 0.0))
        sl, tp = (entry - sl_distance, entry + tp_distance) if side.upper() == "BUY" else (entry + sl_distance, entry - tp_distance)
        if tick:
            floor = initial_stop_floor(symbol)
            bid, ask = float(tick.get("bid") or entry), float(tick.get("ask") or entry)
            sl, tp = (min(sl, bid - floor), max(tp, ask + floor)) if side.upper() == "BUY" else (max(sl, ask + floor), min(tp, bid - floor))
        return round_symbol_price(symbol, sl), round_symbol_price(symbol, tp)
    if str(config.get("strategy_mode", "")).lower() == "codex":
        sl_points = max(0.0, float(config.get("codex_sl_points", 90.0) or 90.0))
        min_sl = max(0.0, float(config.get("codex_min_sl_points", 35.0) or 35.0))
        max_sl = max(min_sl, float(config.get("codex_max_sl_points", 120.0) or 120.0))
        distance = min(max(sl_points, min_sl), max_sl)
        rr = max(0.1, float(config.get("codex_rr", 2.8) or 2.8))
        if side.upper() == "BUY":
            sl = entry - distance
            tp = entry + (distance * rr)
        else:
            sl = entry + distance
            tp = entry - (distance * rr)
        if tick:
            floor = initial_stop_floor(symbol)
            bid = float(tick.get("bid") or entry)
            ask = float(tick.get("ask") or entry)
            if side.upper() == "BUY":
                sl = min(sl, bid - floor)
                tp = max(tp, ask + floor)
            else:
                sl = max(sl, ask + floor)
                tp = min(tp, bid - floor)
        return round_symbol_price(symbol, sl), round_symbol_price(symbol, tp)
    if str(config.get("strategy_mode", "")).lower() == "sma50":
        sl_points = max(0.0, float(config.get("sma_sl_points", 30.0) or 30.0))
        tp_points = max(0.0, float(config.get("sma_tp_points", 100.0) or 100.0))
        point_size = max(0.00000001, float(config.get("sma_point_size", 1.0) or 1.0))
        sl_distance = sl_points * point_size
        tp_distance = tp_points * point_size
        if side.upper() == "BUY":
            sl = entry - sl_distance
            tp = entry + tp_distance
        else:
            sl = entry + sl_distance
            tp = entry - tp_distance
        if tick:
            floor = initial_stop_floor(symbol)
            bid = float(tick.get("bid") or entry)
            ask = float(tick.get("ask") or entry)
            if side.upper() == "BUY":
                sl = min(sl, bid - floor)
                tp = max(tp, ask + floor)
            else:
                sl = max(sl, ask + floor)
                tp = min(tp, bid - floor)
        return round_symbol_price(symbol, sl), round_symbol_price(symbol, tp)
    sl_pct = float(config.get("sl_pct", 0.5)) / 100
    rr = float(config.get("risk_reward", 2.0))
    if side.upper() == "BUY":
        sl = entry * (1 - sl_pct)
        tp = entry * (1 + sl_pct * rr)
    else:
        sl = entry * (1 + sl_pct)
        tp = entry * (1 - sl_pct * rr)
    if tick:
        floor = initial_stop_floor(symbol)
        bid = float(tick.get("bid") or entry)
        ask = float(tick.get("ask") or entry)
        if side.upper() == "BUY":
            sl = min(sl, bid - floor)
            tp = max(tp, ask + floor)
        else:
            sl = max(sl, ask + floor)
            tp = min(tp, bid - floor)
    return round_symbol_price(symbol, sl), round_symbol_price(symbol, tp)


def trailing_sl_value(side: str, price: float, current_sl: float | None) -> float:
    raise RuntimeError("Use trailing_price_target() instead")


def current_strategy_mode() -> str:
    return str(config.get("strategy_mode", "") or "").lower()


def trailing_enabled() -> bool:
    try:
        if current_strategy_mode() == "liquidity_sweep":
            return float(config.get("liquidity_trailing_distance", 0.0) or 0.0) > 0
        if current_strategy_mode() == "sma50":
            return float(config.get("sma_trailing_points", 0.0) or 0.0) > 0
        return (
            float(config.get("trailing_sl_pct", 0.0) or 0.0) > 0
            or float(config.get("trailing_step_points", 0.0) or 0.0) > 0
        )
    except (TypeError, ValueError):
        return False


def trailing_percent_mode() -> bool:
    try:
        if current_strategy_mode() == "sma50":
            return False
        return float(config.get("trailing_sl_pct", 0.0) or 0.0) > 0
    except (TypeError, ValueError):
        return False


def trailing_stop_floor(symbol: str) -> float:
    symbol_info = mt5.symbol_info(symbol)
    point = float(getattr(symbol_info, "point", 0.0) or 0.0)
    if point <= 0:
        point = 0.01
    stop_level_points = float(getattr(symbol_info, "trade_stops_level", 0) or 0.0)
    freeze_level_points = float(getattr(symbol_info, "trade_freeze_level", 0) or 0.0)
    spread = 0.0
    tick = mt5.symbol_info_tick(symbol)
    if tick and tick.ask > 0 and tick.bid > 0:
        spread = abs(float(tick.ask) - float(tick.bid))
    return max(point, stop_level_points * point, freeze_level_points * point, spread)


def trailing_is_armed(symbol: str, side: str, entry_price: float, current_price: float, reference_price: float | None = None) -> bool:
    if not trailing_enabled():
        return False
    symbol_info = mt5.symbol_info(symbol)
    point = float(getattr(symbol_info, "point", 0.0) or 0.0)
    if point <= 0:
        point = 0.01
    if current_strategy_mode() == "liquidity_sweep":
        activation_distance = max(0.0, float(config.get("liquidity_trailing_activation", 0.0) or 0.0))
    elif current_strategy_mode() == "sma50":
        point_size = max(0.00000001, float(config.get("sma_point_size", 1.0) or 1.0))
        activation_distance = float(config.get("sma_trailing_points", 0.0) or 0.0) * point_size
    elif trailing_percent_mode():
        sl_pct = max(0.0, float(config.get("sl_pct", 0.0) or 0.0)) / 100.0
        trailing_pct = max(0.0, float(config.get("trailing_sl_pct", 0.0) or 0.0)) / 100.0
        activation_distance = abs(float(entry_price) * sl_pct) * trailing_pct
    else:
        step_points = float(config.get("trailing_step_points", 0.0) or 0.0)
        buffer_multiplier = float(config.get("trailing_buffer_multiplier", 2.5) or 2.5)
        activation_distance = step_points * point * buffer_multiplier
    activation_distance = max(point, activation_distance)
    ref = float(reference_price if reference_price is not None else current_price)
    favorable_move = ref - entry_price if side.upper() == "BUY" else entry_price - ref
    return favorable_move + (point * 0.5) >= activation_distance


def trailing_price_target(
    symbol: str,
    side: str,
    reference_price: float,
    current_price: float | None = None,
    entry_price: float | None = None,
) -> float:
    """Calculate the trailing stop loss.

    Percent mode trails by a percentage of the configured stop-loss distance.
    Example: SL 0.2% and trailing 4% means the trail gap is 4% of the
    initial SL distance, not 4% of the market price.
    """
    if not trailing_enabled():
        raise RuntimeError("Trailing stop is disabled")
    symbol_info = mt5.symbol_info(symbol)
    point = float(getattr(symbol_info, "point", 0.0) or 0.0)
    if point <= 0:
        point = 0.01
    floor_distance = trailing_stop_floor(symbol)
    min_market_distance = floor_distance * 1.5
    if current_strategy_mode() == "liquidity_sweep":
        distance = max(point, float(config.get("liquidity_trailing_distance", 0.0) or 0.0))
        if side.upper() == "BUY":
            target = reference_price - distance
            if current_price is not None:
                target = min(target, current_price - min_market_distance)
        else:
            target = reference_price + distance
            if current_price is not None:
                target = max(target, current_price + min_market_distance)
        return round_symbol_price(symbol, target)
    if current_strategy_mode() == "sma50":
        point_size = max(0.00000001, float(config.get("sma_point_size", 1.0) or 1.0))
        distance = max(point, float(config.get("sma_trailing_points", 0.0) or 0.0) * point_size)
        if side.upper() == "BUY":
            target = reference_price - distance
            if current_price is not None:
                target = min(target, current_price - min_market_distance)
            return round_symbol_price(symbol, target)
        target = reference_price + distance
        if current_price is not None:
            target = max(target, current_price + min_market_distance)
        return round_symbol_price(symbol, target)
    if trailing_percent_mode():
        sl_pct = max(0.0, float(config.get("sl_pct", 0.0) or 0.0)) / 100.0
        trailing_pct = max(0.0, float(config.get("trailing_sl_pct", 0.0) or 0.0)) / 100.0
        base_price = float(entry_price if entry_price is not None else reference_price)
        sl_distance = max(point, abs(base_price * sl_pct))
        distance = max(point, sl_distance * trailing_pct)
        if side.upper() == "BUY":
            target = reference_price - distance
            if current_price is not None:
                target = min(target, current_price - min_market_distance)
            return round_symbol_price(symbol, target)
        target = reference_price + distance
        if current_price is not None:
            target = max(target, current_price + min_market_distance)
        return round_symbol_price(symbol, target)
    step_points = float(config.get("trailing_step_points", 0.0) or 0.0)
    buffer_multiplier = float(config.get("trailing_buffer_multiplier", 2.5))
    distance = max(point, step_points * point * buffer_multiplier)
    if side.upper() == "BUY":
        target = reference_price - distance
        if current_price is not None:
            target = min(target, current_price - min_market_distance)
        return round_symbol_price(symbol, target)
    target = reference_price + distance
    if current_price is not None:
        target = max(target, current_price + min_market_distance)
    return round_symbol_price(symbol, target)


def break_even_enabled() -> bool:
    try:
        return float(config.get("break_even_trigger_points", 114.0) or 0.0) > 0
    except (TypeError, ValueError):
        return False


def break_even_trigger_distance(symbol: str) -> float:
    trigger_points = float(config.get("break_even_trigger_points", 114.0) or 0.0)
    return max(0.0, trigger_points)


def break_even_offset(symbol: str) -> float:
    offset_points = float(config.get("break_even_offset_points", 0.0) or 0.0)
    return max(0.0, offset_points)


def break_even_target(symbol: str, side: str, entry_price: float) -> float:
    offset = break_even_offset(symbol)
    if side.upper() == "BUY":
        return round(entry_price + offset, 2)
    return round(entry_price - offset, 2)


def trail_reference_price(position_id: int | str, side: str, current_price: float) -> float:
    key = str(position_id)
    side = side.upper()
    with state_lock:
        marks = bot_state.setdefault("trail_marks", {})
        mark = marks.get(key, {})
        if side == "BUY":
            peak = max(float(mark.get("peak", current_price)), current_price)
            marks[key] = {"peak": peak}
            return peak
        trough = min(float(mark.get("trough", current_price)), current_price)
        marks[key] = {"trough": trough}
        return trough


def prune_trail_marks(active_position_ids: list[int | str]) -> None:
    active = {str(pid) for pid in active_position_ids}
    with state_lock:
        marks = bot_state.setdefault("trail_marks", {})
        for key in list(marks.keys()):
            if key not in active:
                marks.pop(key, None)


def signal_trade_context(signal: dict[str, Any] | None) -> dict[str, Any]:
    if not signal:
        return {}
    context: dict[str, Any] = {}
    for source_key, target_key in (
        ("signal_candle_time", "signal_candle_time"),
        ("signal_open", "signal_open"),
        ("signal_close", "signal_close"),
        ("signal_sma", "signal_sma"),
        ("signal_upper_confirm", "signal_upper_confirm"),
        ("signal_lower_confirm", "signal_lower_confirm"),
        ("atr_points", "atr_points"),
        ("atr_price", "atr_price"),
        ("atr_period", "atr_period"),
        ("atr_min_points", "atr_min_points"),
        ("atr_max_points", "atr_max_points"),
        ("signal_reason", "signal_reason"),
        ("signal_source", "signal_source"),
        ("sma_rsi_value", "sma_rsi_value"),
        ("sma_rsi_previous", "sma_rsi_previous"),
        ("sma_rsi_oversold", "sma_rsi_oversold"),
        ("sma_rsi_overbought", "sma_rsi_overbought"),
    ):
        value = signal.get(source_key)
        if value is not None:
            context[target_key] = value
    if "signal_reason" not in context and signal.get("reason"):
        context["signal_reason"] = signal.get("reason")
    return context


def current_atr_trade_context(symbol: str | None) -> dict[str, Any]:
    sym = normalize_market_symbol(symbol or config.get("symbol") or "BTCUSD")
    with state_lock:
        markets = bot_state.get("markets", {}) or {}
        signal = (markets.get(sym) or {}).get("signals")
        if not signal and normalize_market_symbol(bot_state.get("symbol")) == sym:
            signal = bot_state.get("signals")
    if isinstance(signal, dict):
        return signal_trade_context(signal)
    return {}


def paper_enter(side: str, tick: dict[str, Any], symbol: str | None = None, signal: dict[str, Any] | None = None) -> dict[str, Any]:
    enforce_daily_stop_loss_limit()
    symbol = selected_symbol_or_default(symbol)
    entry = tick["ask"] if side == "BUY" else tick["bid"]
    sl, tp = sl_tp(side, entry, symbol, tick)
    position = {
        "id": f"paper-{int(time.time())}",
        "mode": "paper",
        "symbol": symbol,
        "type": side,
        "volume": symbol_volume(symbol),
        "open": round(entry, 2),
        "stop_loss": sl,
        "take_profit": tp,
        "fixed_stop_loss": sl,
        "fixed_take_profit": tp,
        "opened_at": utc_now(),
        "status": "open",
        **signal_trade_context(signal),
    }
    set_paper_position(symbol, position)
    log_trade("ENTRY", position)
    return position


def paper_unrealized_pnl(pos: dict[str, Any], tick: dict[str, Any]) -> float | None:
    if not pos or not tick:
        return None
    side = str(pos.get("type", "")).upper()
    if side not in ("BUY", "SELL"):
        return None
    try:
        entry = float(pos.get("open", 0.0) or 0.0)
        volume = float(pos.get("volume", 0.0) or 0.0)
        price = float(tick["bid"] if side == "BUY" else tick["ask"])
    except (KeyError, TypeError, ValueError):
        return None
    pnl_points = (price - entry) if side == "BUY" else (entry - price)
    return round(pnl_points * volume, 2)


def paper_manage(tick: dict[str, Any], symbol: str | None = None) -> None:
    symbol = selected_symbol_or_default(symbol)
    pos = paper_position_for(symbol)
    if not pos or pos.get("status") != "open":
        return
    side = pos["type"]
    price = tick["bid"] if side == "BUY" else tick["ask"]
    entry_price = float(pos.get("open", 0.0) or 0.0)

    if break_even_enabled():
        trigger_distance = break_even_trigger_distance(symbol)
        break_even_sl = break_even_target(symbol, side, entry_price)
        if side == "BUY":
            favorable_move = price - entry_price
            if favorable_move >= trigger_distance and float(pos.get("stop_loss", entry_price)) < break_even_sl:
                pos["stop_loss"] = break_even_sl
                pos["break_even_armed"] = True
        else:
            favorable_move = entry_price - price
            if favorable_move >= trigger_distance and float(pos.get("stop_loss", entry_price)) > break_even_sl:
                pos["stop_loss"] = break_even_sl
                pos["break_even_armed"] = True

    if trailing_enabled():
        reference_price = trail_reference_price(pos["id"], side, price)
        pos["trail_reference"] = reference_price
        if trailing_is_armed(symbol, side, entry_price, price, reference_price):
            new_sl = trailing_price_target(symbol, side, reference_price, price, entry_price)
            current_sl = float(pos.get("stop_loss", entry_price))
            if (side == "BUY" and new_sl > current_sl) or (side == "SELL" and new_sl < current_sl):
                pos["stop_loss"] = new_sl
    hit_sl = price <= pos["stop_loss"] if side == "BUY" else price >= pos["stop_loss"]
    hit_tp = price >= pos["take_profit"] if side == "BUY" else price <= pos["take_profit"]
    pos["current_price"] = round(price, 2)
    unrealized = paper_unrealized_pnl(pos, tick)
    if unrealized is not None:
        pos["profit"] = unrealized
        pos["unrealized"] = unrealized
    if not hit_sl and not hit_tp:
        return
    pnl = unrealized if unrealized is not None else 0.0
    pos.update({"status": "closed", "closed_at": utc_now(), "exit": round(price, 2), "pnl": pnl})
    update_paper_pnl(symbol, pnl)
    log_trade("EXIT", pos)
    set_paper_position(symbol, None)


def paper_exit_now(symbol: str, tick: dict[str, Any] | None = None) -> dict[str, Any] | None:
    symbol = selected_symbol_or_default(symbol)
    pos = paper_position_for(symbol)
    if not pos or pos.get("status") != "open":
        return None
    side = pos["type"]
    if tick:
        price = tick["bid"] if side == "BUY" else tick["ask"]
    else:
        price = float(pos.get("open", 0.0))
    pnl_points = (price - pos["open"]) if side == "BUY" else (pos["open"] - price)
    pnl = round(pnl_points * float(pos["volume"]), 2)
    pos.update({"status": "closed", "closed_at": utc_now(), "exit": round(price, 2), "pnl": pnl, "exit_reason": "stop_button"})
    update_paper_pnl(symbol, pnl)
    set_paper_position(symbol, None)
    log_trade("EXIT", pos)
    return pos


def live_enter(side: str, tick: dict[str, Any], symbol: str | None = None, signal: dict[str, Any] | None = None) -> dict[str, Any]:
    enforce_daily_stop_loss_limit()
    symbol = selected_symbol_or_default(symbol)
    if not config.get("allow_live_trading"):
        raise RuntimeError("Live trading blocked: set allow_live_trading=true in data/config.json")
    allowed, trade_err = mt5_terminal_trade_status()
    if not allowed:
        raise RuntimeError(trade_err)
    order_type = mt5.ORDER_TYPE_BUY if side == "BUY" else mt5.ORDER_TYPE_SELL
    entry = tick["ask"] if side == "BUY" else tick["bid"]
    sl, tp = sl_tp(side, entry, symbol, tick)
    request_data = {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": symbol,
        "volume": symbol_volume(symbol),
        "type": order_type,
        "price": entry,
        "sl": sl,
        "tp": tp,
        "deviation": 30,
        "magic": int(config.get("magic", 628517300)),
        "comment": str(config.get("comment", "MT5 Algo Bot")),
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": mt5.ORDER_FILLING_IOC,
    }
    result = mt5.order_send(request_data)
    if result is None:
        raise RuntimeError(f"order_send returned None: {mt5.last_error()}")
    raw = result._asdict()
    if raw.get("retcode") != mt5.TRADE_RETCODE_DONE:
        raise RuntimeError(f"Live order failed: {raw}")
    trade = {
        "id": raw.get("order") or raw.get("deal"),
        "position_id": raw.get("order"),
        "mode": "live",
        "symbol": symbol,
        "type": side,
        "volume": symbol_volume(symbol),
        "open": round(entry, 2),
        "stop_loss": sl,
        "take_profit": tp,
        "fixed_stop_loss": sl,
        "fixed_take_profit": tp,
        "opened_at": utc_now(),
        "broker_result": raw,
        **signal_trade_context(signal),
    }
    log_trade("ENTRY", trade)
    return trade


def live_trail_position(position: dict[str, Any], tick: dict[str, Any]) -> dict[str, Any]:
    side = position["type"]
    current_price = tick["bid"] if side == "BUY" else tick["ask"]
    current_sl = position.get("stop_loss")
    current_tp = position.get("take_profit")
    symbol_info = mt5.symbol_info(position["symbol"])
    entry_price = float(position.get("open", 0.0) or 0.0)
    if break_even_enabled():
        trigger_distance = break_even_trigger_distance(position["symbol"])
        target_break_even = break_even_target(position["symbol"], side, entry_price)
        if side == "BUY":
            favorable_move = current_price - entry_price
            if favorable_move >= trigger_distance and (current_sl is None or float(current_sl) < target_break_even):
                request_data = {
                    "action": mt5.TRADE_ACTION_SLTP,
                    "position": int(position["id"]),
                    "symbol": position["symbol"],
                    "sl": target_break_even,
                    "tp": current_tp,
                    "magic": int(config.get("magic", 628517300)),
                    "comment": "Break-even stop update",
                }
                result = mt5.order_send(request_data)
                if result is not None:
                    raw = result._asdict()
                    if raw.get("retcode") == mt5.TRADE_RETCODE_DONE:
                        return {
                            "updated": True,
                            "reason": "break_even",
                            "side": side,
                            "current_price": round(current_price, 2),
                            "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                            "target_sl": target_break_even,
                            "reference_price": round(entry_price, 2),
                            "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
                            "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                            "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                            "floor_distance": trailing_stop_floor(position["symbol"]),
                            "broker_sl": target_break_even,
                            "result": raw,
                        }
                    return {
                        "updated": False,
                        "reason": "break_even_failed",
                        "side": side,
                        "current_price": round(current_price, 2),
                        "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                        "target_sl": target_break_even,
                        "reference_price": round(entry_price, 2),
                        "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
                        "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                        "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                        "floor_distance": trailing_stop_floor(position["symbol"]),
                        "error": raw,
                    }
        else:
            favorable_move = entry_price - current_price
            if favorable_move >= trigger_distance and (current_sl is None or float(current_sl) > target_break_even):
                request_data = {
                    "action": mt5.TRADE_ACTION_SLTP,
                    "position": int(position["id"]),
                    "symbol": position["symbol"],
                    "sl": target_break_even,
                    "tp": current_tp,
                    "magic": int(config.get("magic", 628517300)),
                    "comment": "Break-even stop update",
                }
                result = mt5.order_send(request_data)
                if result is not None:
                    raw = result._asdict()
                    if raw.get("retcode") == mt5.TRADE_RETCODE_DONE:
                        return {
                            "updated": True,
                            "reason": "break_even",
                            "side": side,
                            "current_price": round(current_price, 2),
                            "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                            "target_sl": target_break_even,
                            "reference_price": round(entry_price, 2),
                            "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
                            "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                            "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                            "floor_distance": trailing_stop_floor(position["symbol"]),
                            "broker_sl": target_break_even,
                            "result": raw,
                        }
                    return {
                        "updated": False,
                        "reason": "break_even_failed",
                        "side": side,
                        "current_price": round(current_price, 2),
                        "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                        "target_sl": target_break_even,
                        "reference_price": round(entry_price, 2),
                        "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
                        "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                        "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                        "floor_distance": trailing_stop_floor(position["symbol"]),
                        "error": raw,
                    }
    if not trailing_enabled():
        return {
            "updated": False,
            "reason": "disabled",
            "side": side,
            "current_price": round(current_price, 2),
            "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
            "target_sl": round(float(current_sl), 2) if current_sl is not None else None,
            "reference_price": None,
            "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
            "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
            "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
            "floor_distance": None,
        }
    reference_price = trail_reference_price(position["id"], side, current_price)
    if not trailing_is_armed(position["symbol"], side, entry_price, current_price, reference_price):
        favorable_move = current_price - entry_price if side == "BUY" else entry_price - current_price
        reference_move = reference_price - entry_price if side == "BUY" else entry_price - reference_price
        favorable_pct = (reference_move / entry_price * 100.0) if entry_price > 0 else 0.0
        return {
            "updated": False,
            "reason": "trailing_not_armed",
            "side": side,
            "current_price": round(current_price, 2),
            "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
            "target_sl": round(float(current_sl), 2) if current_sl is not None else None,
            "reference_price": round(entry_price, 2),
            "peak_price": round(reference_price, 2),
            "favorable_move": round(favorable_move, 2),
            "favorable_pct": round(favorable_pct, 2),
            "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
            "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
            "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
            "floor_distance": trailing_stop_floor(position["symbol"]),
        }
    new_sl = trailing_price_target(position["symbol"], side, reference_price, current_price, entry_price)
    if current_sl is not None:
        if side == "BUY" and new_sl <= float(current_sl):
            return {
                "updated": False,
                "reason": "no_favorable_move",
                "side": side,
                "current_price": round(current_price, 2),
                "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                "target_sl": new_sl,
                "reference_price": round(reference_price, 2),
                "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
                "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                "floor_distance": trailing_stop_floor(position["symbol"]),
            }
        if side == "SELL" and new_sl >= float(current_sl):
            return {
                "updated": False,
                "reason": "no_favorable_move",
                "side": side,
                "current_price": round(current_price, 2),
                "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                "target_sl": new_sl,
                "reference_price": round(reference_price, 2),
                "point": float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else None,
                "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                "floor_distance": trailing_stop_floor(position["symbol"]),
            }
    point = float(getattr(symbol_info, "point", 0.0) or 0.0) if symbol_info else 0.01
    floor_distance = trailing_stop_floor(position["symbol"])
    widen = max(point, floor_distance)
    attempt_sl = float(new_sl)
    attempts: list[dict[str, Any]] = []

    for _ in range(8):
        request_data = {
            "action": mt5.TRADE_ACTION_SLTP,
            "position": int(position["id"]),
            "symbol": position["symbol"],
            "sl": round(attempt_sl, 2),
            "tp": current_tp,
            "magic": int(config.get("magic", 628517300)),
            "comment": "Trailing stop update",
        }
        result = mt5.order_send(request_data)
        if result is None:
            attempts.append({"sl": round(attempt_sl, 2), "error": f"order_send returned None: {mt5.last_error()}"})
            attempt_sl = attempt_sl - widen if side == "BUY" else attempt_sl + widen
            widen *= 1.5
            continue

        raw = result._asdict()
        attempts.append({"sl": round(attempt_sl, 2), "retcode": raw.get("retcode"), "comment": raw.get("comment")})
        if raw.get("retcode") == mt5.TRADE_RETCODE_DONE:
            return {
                "updated": True,
                "side": side,
                "current_price": round(current_price, 2),
                "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
                "target_sl": new_sl,
                "reference_price": round(reference_price, 2),
                "point": point,
                "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
                "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
                "floor_distance": floor_distance,
                "broker_sl": round(attempt_sl, 2),
                "attempts": attempts,
                "result": raw,
            }

        comment = str(raw.get("comment", "")).lower()
        if raw.get("retcode") in (mt5.TRADE_RETCODE_INVALID_STOPS, 10029, 10016) or "close to market" in comment:
            attempt_sl = attempt_sl - widen if side == "BUY" else attempt_sl + widen
            if side == "BUY":
                attempt_sl = min(attempt_sl, current_price - widen)
            else:
                attempt_sl = max(attempt_sl, current_price + widen)
            widen *= 1.5
            continue

        return {
            "updated": False,
            "error": raw,
            "side": side,
            "current_price": round(current_price, 2),
            "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
            "target_sl": new_sl,
            "reference_price": round(reference_price, 2),
            "point": point,
            "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
            "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
            "floor_distance": floor_distance,
            "attempts": attempts,
        }

    return {
        "updated": False,
        "error": attempts[-1] if attempts else "trailing update failed",
        "side": side,
        "current_price": round(current_price, 2),
        "current_sl": round(float(current_sl), 2) if current_sl is not None else None,
        "target_sl": new_sl,
        "reference_price": round(reference_price, 2),
        "point": point,
        "stops_level": int(getattr(symbol_info, "trade_stops_level", 0) or 0) if symbol_info else None,
        "freeze_level": int(getattr(symbol_info, "trade_freeze_level", 0) or 0) if symbol_info else None,
        "floor_distance": floor_distance,
        "attempts": attempts,
    }


def close_live_positions(symbol: str | None = None) -> list[dict[str, Any]]:
    allowed, trade_err = mt5_terminal_trade_status()
    if not allowed:
        return [{"closed": False, "error": trade_err, "symbol": symbol}]
    closed = []
    positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()
    positions = positions or []
    for pos in positions:
        raw_pos = pos._asdict()
        tick = mt5.symbol_info_tick(raw_pos["symbol"])
        symbol_info = mt5.symbol_info(raw_pos["symbol"])
        if not tick:
            closed.append({"id": raw_pos.get("ticket"), "error": "No tick available"})
            continue
        is_buy = raw_pos.get("type") == mt5.POSITION_TYPE_BUY
        close_type = mt5.ORDER_TYPE_SELL if is_buy else mt5.ORDER_TYPE_BUY
        close_price = float(tick.bid if is_buy else tick.ask)
        base_request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": raw_pos["ticket"],
            "symbol": raw_pos["symbol"],
            "volume": raw_pos["volume"],
            "type": close_type,
            "price": close_price,
            "deviation": 50,
            "magic": int(config.get("magic", 628517300)),
            "comment": "Stop button exit",
            "type_time": mt5.ORDER_TIME_GTC,
        }
        filling_modes = []
        if symbol_info and getattr(symbol_info, "filling_mode", None) is not None:
            filling_modes.append(symbol_info.filling_mode)
        filling_modes.extend([mt5.ORDER_FILLING_IOC, mt5.ORDER_FILLING_FOK, mt5.ORDER_FILLING_RETURN])
        filling_modes = list(dict.fromkeys(filling_modes))
        raw_result = None
        attempts = []
        for filling_mode in filling_modes:
            request_data = {**base_request, "type_filling": filling_mode}
            result = mt5.order_send(request_data)
            if result is None:
                attempts.append({"filling_mode": filling_mode, "error": f"order_send returned None: {mt5.last_error()}"})
                continue
            raw_result = result._asdict()
            attempts.append({"filling_mode": filling_mode, "retcode": raw_result.get("retcode"), "comment": raw_result.get("comment")})
            if raw_result.get("retcode") == mt5.TRADE_RETCODE_DONE:
                break
        if raw_result is None:
            closed.append({"id": raw_pos.get("ticket"), "closed": False, "attempts": attempts})
            continue
        exit_row = {
            "id": raw_pos.get("ticket"),
            "mode": "live",
            "symbol": raw_pos.get("symbol"),
            "type": "BUY" if is_buy else "SELL",
            "volume": raw_pos.get("volume"),
            "open": raw_pos.get("price_open"),
            "exit": close_price,
            "stop_loss": raw_pos.get("sl"),
            "take_profit": raw_pos.get("tp"),
            "pnl": raw_pos.get("profit"),
            "exit_reason": "stop_button",
            "broker_result": raw_result,
        }
        if raw_result.get("retcode") == mt5.TRADE_RETCODE_DONE:
            log_trade("EXIT", exit_row)
            closed.append({"id": raw_pos.get("ticket"), "closed": True, "exit": close_price, "attempts": attempts, "result": raw_result})
        else:
            closed.append({"id": raw_pos.get("ticket"), "closed": False, "attempts": attempts, "error": raw_result})
    return closed


def stop_and_exit_positions() -> dict[str, Any]:
    stop_event.set()
    symbols = configured_run_symbols()
    result: dict[str, Any] = {"symbols": symbols, "paper_exits": [], "live_exits": []}
    ok, err = mt5_connect()
    if not ok:
        raise RuntimeError(err)
    try:
        for symbol in symbols:
            tick = latest_tick(symbol)
            paper_exit = paper_exit_now(symbol, tick)
            if paper_exit:
                result["paper_exits"].append(paper_exit)
        for symbol in symbols:
            result["live_exits"].extend(close_live_positions(symbol))
        with state_lock:
            bot_state["trail_marks"] = {}
            bot_state["paper_positions"] = {}
        account = account_snapshot()
        positions = positions_snapshot()
        with state_lock:
            bot_state.update(
                {
                    "running": False,
                    "status": "stopped",
                    "account": account,
                    "positions": positions,
                    "open_position": positions[0] if positions else None,
                    "bid": None,
                    "ask": None,
                    "price": None,
                    "last_update": utc_now(),
                    "last_error": None,
                    "blocked_reason": None,
                }
            )
        return result
    finally:
        pass


def log_trade(event: str, trade: dict[str, Any]) -> None:
    trade_with_context = dict(trade)
    if trade_with_context.get("atr_points") in (None, ""):
        trade_with_context.update({k: v for k, v in current_atr_trade_context(trade_with_context.get("symbol")).items() if trade_with_context.get(k) in (None, "")})
    row = enrich_trade_row(event, {"time": utc_now(), "event": event, **trade_with_context})
    if trade_unique_key(row) in {trade_unique_key(existing) for existing in trade_log}:
        return
    trade_log.append(row)
    if event == "EXIT" and str(config.get("strategy_mode", "")).lower() == "kattyy":
        trade_type = str(row.get("type", "")).upper()
        side = "LONG" if trade_type in ("BUY", "LONG") else "SHORT" if trade_type in ("SELL", "SHORT") else None
        if side:
            with state_lock:
                bot_state["kattyy_reentry_lock"] = {"side": side, "created_at": utc_now()}
    bot_state["trades_today"] = sum(1 for t in trade_log if t["time"][:10] == utc_now()[:10] and t["event"] == "ENTRY")
    save_trades()


def trade_page_response(page: int | None = None, page_size: int | None = None, symbol: str | None = None) -> dict[str, Any]:
    return trade_page_data(page or 1, page_size or TRADE_LOG_PAGE_SIZE, symbol=symbol)


def load_saved_btcusd_candles(from_date: str | None = None, to_date: str | None = None) -> pd.DataFrame:
    path = candle_csv_path("BTCUSD", "M1")
    if not path.exists():
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
    frame = pd.read_csv(path)
    if frame.empty:
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume"])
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
    frame["time"] = pd.to_datetime(frame["time"], format="mixed", errors="coerce")
    if frame["time"].dt.tz is None:
        frame["time"] = frame["time"].dt.tz_localize("Asia/Kolkata", nonexistent="shift_forward", ambiguous="NaT")
    else:
        frame["time"] = frame["time"].dt.tz_convert("Asia/Kolkata")
    for col in ("open", "high", "low", "close", "volume"):
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    frame = frame.dropna(subset=["time", "open", "high", "low", "close"]).sort_values("time")
    if from_date:
        frame = frame[frame["time"].dt.date >= dt.date.fromisoformat(from_date)]
    if to_date:
        frame = frame[frame["time"].dt.date <= dt.date.fromisoformat(to_date)]
    return frame[["time", "open", "high", "low", "close", "volume"]].reset_index(drop=True)


def ema_backtest_signal(frame: pd.DataFrame, cfg: dict[str, Any]) -> str:
    if len(frame) < 3:
        return "neutral"
    fast = int(cfg.get("fast_ema", 5))
    slow = int(cfg.get("slow_ema", 39))
    rsi_period = int(cfg.get("rsi_period", 14))
    closes = frame["close"].astype(float)
    fast_ema = closes.ewm(span=fast, adjust=False).mean().iloc[-1]
    slow_ema = closes.ewm(span=slow, adjust=False).mean().iloc[-1]
    rsi_value = rsi(closes, rsi_period).iloc[-1]
    rsi_value = float(rsi_value) if pd.notna(rsi_value) else 50.0
    if fast_ema > slow_ema and rsi_value >= float(cfg.get("rsi_buy_above", 52)):
        return "buy"
    if fast_ema < slow_ema and rsi_value <= float(cfg.get("rsi_sell_below", 48)):
        return "sell"
    return "neutral"


def strategy_signal_for_backtest(strategy: str, frame: pd.DataFrame, cfg: dict[str, Any]) -> str:
    if strategy == "kattyy":
        return str(kattyy_strategy.calculate_signal(frame, cfg).get("combined", "neutral"))
    if strategy == "adaptive_supertrend":
        return str(adaptive_supertrend_strategy.calculate_signal(frame, cfg).get("combined", "neutral"))
    if strategy == "codex":
        return str(codex_strategy.calculate_signal(frame, cfg).get("combined", "neutral"))
    if strategy == "sma50":
        return str(calculate_sma_signal(frame, cfg).get("combined", "neutral"))
    if strategy == "ml":
        return "neutral"
    return ema_backtest_signal(frame, cfg)


def backtest_lot_size() -> float:
    return max(0.0, float(config.get("volume_btc", config.get("volume", 0.2)) or 0.0))


def backtest_commission_per_trade(lot_size: float) -> float:
    base_lot = 0.2
    base_commission = 3.0
    if base_lot <= 0:
        return 0.0
    return round(base_commission * (float(lot_size) / base_lot), 2)


def pct_value(value: float, base: float) -> float:
    if base == 0:
        return 0.0
    return round((value / base) * 100.0, 2)


def kattyy_backtest_params(cfg: dict[str, Any]) -> dict[str, Any]:
    return {
        "lookback": int(cfg.get("kattyy_lookback_period", 8)),
        "rr": float(cfg.get("kattyy_rr_ratio", 1.0)),
        "trend_filter": bool(cfg.get("kattyy_use_trend_filter", False)),
        "trend_period": int(cfg.get("kattyy_trend_period", 200)),
        "buffer_pct": float(cfg.get("kattyy_breakout_buffer_pct", 0.0)),
        "atr_mult": float(cfg.get("kattyy_breakout_atr_multiplier", 0.0)),
        "aggressive": bool(cfg.get("kattyy_aggressive_mode", True)),
        "entry_mode": str(cfg.get("kattyy_entry_mode", "none") or "none"),
    }


def backtest_exit_params(cfg: dict[str, Any]) -> dict[str, Any]:
    trailing_step = float(cfg.get("trailing_step_points", cfg.get("trailing_sl_pct", 0.0)) or 0.0)
    trailing_multiplier = float(cfg.get("trailing_buffer_multiplier", 1.0) or 1.0)
    break_even_trigger = float(cfg.get("break_even_trigger_points", 0.0) or 0.0)
    break_even_offset = float(cfg.get("break_even_offset_points", 0.0) or 0.0)
    if trailing_step > 0 and break_even_trigger > 0:
        exit_mode = "trailing_plus_breakeven"
    elif trailing_step > 0:
        exit_mode = "trailing_only"
    elif break_even_trigger > 0:
        exit_mode = "breakeven_only"
    else:
        exit_mode = "fixed_only"
    return {
        "exit_mode": exit_mode,
        "trail_step": trailing_step,
        "trail_mult": trailing_multiplier,
        "be_trigger": break_even_trigger,
        "be_offset": break_even_offset,
    }


def profit_factor_value(gross_profit: float, gross_loss: float) -> float:
    if gross_loss == 0:
        return round(gross_profit, 2) if gross_profit else 0.0
    return round(gross_profit / abs(gross_loss), 2)


def backtest_slippage_points(slippage_ticks: int | float = 0, tick_size: float = 0.01) -> float:
    return max(0.0, float(slippage_ticks or 0.0)) * max(0.0, float(tick_size or 0.0))


def backtest_trade_cost(
    entry_price: float,
    exit_price: float,
    lot_size: float,
    commission_per_trade: float,
    fee_pct_per_side: float | None = None,
) -> float:
    if fee_pct_per_side is None:
        return float(commission_per_trade)
    fee_fraction = max(0.0, float(fee_pct_per_side)) / 100.0
    return (abs(float(entry_price)) + abs(float(exit_price))) * float(lot_size) * fee_fraction


def realistic_bar_exit(
    side: str,
    high: float,
    low: float,
    stop_loss: float,
    take_profit: float,
    slippage_points: float = 0.0,
) -> dict[str, Any] | None:
    """Evaluate one candle with conservative stop-first intrabar sequencing."""
    side = side.upper()
    high = float(high)
    low = float(low)
    stop_loss = float(stop_loss)
    take_profit = float(take_profit)
    slippage_points = max(0.0, float(slippage_points or 0.0))
    if side == "LONG":
        stop_hit = low <= stop_loss
        target_hit = high >= take_profit
        if stop_hit:
            return {
                "exit_price": stop_loss - slippage_points,
                "exit_reason": "SL",
                "intrabar_stop": True,
                "same_bar_sl_tp": bool(target_hit),
            }
        if target_hit:
            return {
                "exit_price": take_profit - slippage_points,
                "exit_reason": "TP",
                "intrabar_stop": False,
                "same_bar_sl_tp": False,
            }
        return None
    if side == "SHORT":
        stop_hit = high >= stop_loss
        target_hit = low <= take_profit
        if stop_hit:
            return {
                "exit_price": stop_loss + slippage_points,
                "exit_reason": "SL",
                "intrabar_stop": True,
                "same_bar_sl_tp": bool(target_hit),
            }
        if target_hit:
            return {
                "exit_price": take_profit + slippage_points,
                "exit_reason": "TP",
                "intrabar_stop": False,
                "same_bar_sl_tp": False,
            }
        return None
    raise ValueError(f"Unknown side: {side}")


def backtest_trade_statistics(trades: list[dict[str, Any]], starting_capital: float) -> dict[str, Any]:
    pnls = [float(trade.get("pnl", 0.0) or 0.0) for trade in trades]
    wins = [pnl for pnl in pnls if pnl > 0]
    losses = [pnl for pnl in pnls if pnl < 0]
    expectancy = sum(pnls) / len(pnls) if pnls else 0.0
    if len(pnls) > 1:
        mean = expectancy
        variance = sum((pnl - mean) ** 2 for pnl in pnls) / (len(pnls) - 1)
        std = math.sqrt(variance)
        sharpe = (mean / std) * math.sqrt(len(pnls)) if std > 0 else 0.0
    else:
        sharpe = 0.0
    return {
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "expectancy": round(expectancy, 2),
        "sharpe": round(sharpe, 2),
        "expectancy_pct": pct_value(expectancy, float(starting_capital)),
    }


def kattyy_signal_frame_for_backtest(frame: pd.DataFrame, params: dict[str, Any]) -> pd.DataFrame:
    signal_frame = kattyy_strategy._build_breakout_frame(
        frame,
        params["lookback"],
        params["trend_period"],
        params["buffer_pct"] / 100.0,
        params["atr_mult"],
    )
    if params["trend_filter"]:
        signal_frame["longSignal"] = signal_frame["longSignal"] & ((signal_frame["close"] >= signal_frame["EMA"]) | signal_frame["trend_rising"])
        signal_frame["shortSignal"] = signal_frame["shortSignal"] & ((signal_frame["close"] <= signal_frame["EMA"]) | signal_frame["trend_falling"])
    if params["aggressive"]:
        momentum_long = (signal_frame["close"] > signal_frame["EMA"]) & (signal_frame["close"] > signal_frame["prev_close"]) & signal_frame["green_candle"]
        momentum_short = (signal_frame["close"] < signal_frame["EMA"]) & (signal_frame["close"] < signal_frame["prev_close"]) & signal_frame["red_candle"]
        if params["trend_filter"]:
            momentum_long = momentum_long & signal_frame["trend_rising"]
            momentum_short = momentum_short & signal_frame["trend_falling"]
        signal_frame["longSignal"] = signal_frame["longSignal"] | momentum_long
        signal_frame["shortSignal"] = signal_frame["shortSignal"] | momentum_short
    return signal_frame


def run_kattyy_managed_exit_backtest(
    frame: pd.DataFrame,
    params: dict[str, Any],
    exit_params: dict[str, Any],
    lot_size: float,
    starting_capital: float,
    slippage_ticks: int | float = 0,
    fee_pct_per_side: float | None = None,
    signal_filter: pd.Series | None = None,
    filter_name: str | None = None,
) -> dict[str, Any]:
    signal_frame = kattyy_signal_frame_for_backtest(frame, params)
    opens = signal_frame["open"].to_numpy(dtype=float)
    highs = signal_frame["high"].to_numpy(dtype=float)
    lows = signal_frame["low"].to_numpy(dtype=float)
    closes = signal_frame["close"].to_numpy(dtype=float)
    times = signal_frame["time"].tolist()
    long_signals = signal_frame["longSignal"].to_numpy(dtype=bool)
    short_signals = signal_frame["shortSignal"].to_numpy(dtype=bool)
    if signal_filter is not None:
        allowed_entries = signal_filter.reindex(signal_frame.index, fill_value=False).to_numpy(dtype=bool)
        long_signals = long_signals & allowed_entries
        short_signals = short_signals & allowed_entries
    upper_thresholds = signal_frame["upper_threshold"].to_numpy(dtype=float)
    lower_thresholds = signal_frame["lower_threshold"].to_numpy(dtype=float)
    entry_mode = str(params.get("entry_mode", "none") or "none")

    capital = float(starting_capital)
    peak = capital
    max_drawdown = 0.0
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    stopped_early = False
    gross_profit = 0.0
    gross_loss = 0.0
    wins = 0
    losses = 0
    last_exit_side: str | None = None
    reentry_reset = {"LONG": True, "SHORT": True}
    trail_distance = float(exit_params["trail_step"]) * float(exit_params["trail_mult"]) * 0.01
    trail_activation = float(exit_params.get("trail_activation", 0.0) or 0.0)
    be_trigger = float(exit_params["be_trigger"])
    be_offset = float(exit_params["be_offset"])
    commission_per_trade = backtest_commission_per_trade(lot_size)
    total_commission = 0.0
    slippage_points = backtest_slippage_points(slippage_ticks)

    for i in range(1, len(closes)):
        high = highs[i]
        low = lows[i]
        if position is None:
            if i + 1 >= len(closes):
                continue
            if entry_mode == "pullback_level":
                if not reentry_reset["LONG"] and low <= upper_thresholds[i]:
                    reentry_reset["LONG"] = True
                if not reentry_reset["SHORT"] and high >= lower_thresholds[i]:
                    reentry_reset["SHORT"] = True

            desired_side = "LONG" if long_signals[i] else "SHORT" if short_signals[i] else None
            if entry_mode == "pullback_level" and desired_side and last_exit_side == desired_side and not reentry_reset[desired_side]:
                desired_side = None

            if desired_side == "LONG":
                entry = opens[i + 1] + slippage_points
                sl = lows[i]
                risk = entry - sl
                if risk > 0 and math.isfinite(risk):
                    position = {
                        "type": "LONG",
                        "entry": entry,
                        "sl": sl,
                        "tp": entry + risk * params["rr"],
                        "trail_reference": entry,
                        "entry_time": times[i + 1],
                        "entry_signal_time": times[i],
                    }
            elif desired_side == "SHORT":
                entry = opens[i + 1] - slippage_points
                sl = highs[i]
                risk = sl - entry
                if risk > 0 and math.isfinite(risk):
                    position = {
                        "type": "SHORT",
                        "entry": entry,
                        "sl": sl,
                        "tp": entry - risk * params["rr"],
                        "trail_reference": entry,
                        "entry_time": times[i + 1],
                        "entry_signal_time": times[i],
                    }
            continue

        side = position["type"]
        exit_event = realistic_bar_exit(side, high, low, position["sl"], position["tp"], slippage_points)
        if exit_event is None:
            if side == "LONG":
                if be_trigger > 0 and high - position["entry"] >= be_trigger:
                    position["sl"] = max(position["sl"], round(position["entry"] + be_offset, 2))
                if trail_distance > 0 and (high - position["entry"]) >= trail_activation:
                    position["trail_reference"] = max(position["trail_reference"], high)
                    position["sl"] = max(position["sl"], round(position["trail_reference"] - trail_distance, 2))
            else:
                if be_trigger > 0 and position["entry"] - low >= be_trigger:
                    position["sl"] = min(position["sl"], round(position["entry"] - be_offset, 2))
                if trail_distance > 0 and (position["entry"] - low) >= trail_activation:
                    position["trail_reference"] = min(position["trail_reference"], low)
                    position["sl"] = min(position["sl"], round(position["trail_reference"] + trail_distance, 2))
            continue

        exit_price = float(exit_event["exit_price"])
        exit_reason = str(exit_event["exit_reason"])
        raw_pnl = exit_price - position["entry"] if side == "LONG" else position["entry"] - exit_price

        gross_pnl = raw_pnl * lot_size
        commission = backtest_trade_cost(position["entry"], exit_price, lot_size, commission_per_trade, fee_pct_per_side)
        pnl = gross_pnl - commission
        total_commission += commission
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        if pnl > 0:
            gross_profit += pnl
            wins += 1
        else:
            gross_loss += pnl
            losses += 1
        last_exit_side = side
        if entry_mode == "pullback_level":
            reentry_reset[side] = False
        trades.append(
            {
                "entry_time": position["entry_time"].isoformat() if hasattr(position["entry_time"], "isoformat") else str(position["entry_time"]),
                "exit_time": times[i].isoformat() if hasattr(times[i], "isoformat") else str(times[i]),
                "type": side,
                "entry_price": round(float(position["entry"]), 2),
                "exit_price": round(float(exit_price), 2),
                "stop_loss": round(float(position["sl"]), 2),
                "take_profit": round(float(position["tp"]), 2),
                "exit_reason": exit_reason,
                "intrabar_stop": bool(exit_event["intrabar_stop"]),
                "same_bar_sl_tp": bool(exit_event["same_bar_sl_tp"]),
                "slippage_ticks": float(slippage_ticks or 0.0),
                "lot_size": lot_size,
                "gross_pnl": round(gross_pnl, 2),
                "commission": round(commission, 2),
                "pnl": round(pnl, 2),
                "capital": round(capital, 2),
            }
        )
        position = None
        if capital <= 0:
            stopped_early = True
            break

    net_pnl = capital - float(starting_capital)
    stats = backtest_trade_statistics(trades, float(starting_capital))
    return {
        "summary": {
            "total_trades": len(trades),
            "winning_trades": wins,
            "losing_trades": losses,
            "win_rate": round((wins / len(trades) * 100.0) if trades else 0.0, 2),
            "net_pnl": round(net_pnl, 2),
            "gross_pnl": round(net_pnl + total_commission, 2),
            "commission_per_trade": commission_per_trade,
            "total_commission": round(total_commission, 2),
            "fee_pct_per_side": fee_pct_per_side,
            "slippage_ticks": float(slippage_ticks or 0.0),
            "slippage_points": round(slippage_points, 8),
            "filter_name": filter_name,
            "final_capital": round(capital, 2),
            "max_drawdown": round(max_drawdown, 2),
            "return_pct": pct_value(net_pnl, float(starting_capital)),
            "max_drawdown_pct": pct_value(max_drawdown, float(starting_capital)),
            "profit_factor": profit_factor_value(gross_profit, gross_loss),
            **stats,
            "stopped_early": stopped_early,
        },
        "trades": trades,
    }


def run_sma50_backtest(
    frame: pd.DataFrame,
    cfg: dict[str, Any],
    lot_size: float,
    starting_capital: float,
    slippage_ticks: int | float = 0,
    fee_pct_per_side: float | None = None,
) -> dict[str, Any]:
    signal_frame = sma_signal_frame(frame, cfg)
    opens = signal_frame["open"].to_numpy(dtype=float)
    highs = signal_frame["high"].to_numpy(dtype=float)
    lows = signal_frame["low"].to_numpy(dtype=float)
    times = signal_frame["time"].tolist()
    long_signals = signal_frame["longSignal"].fillna(False).to_numpy(dtype=bool)
    short_signals = signal_frame["shortSignal"].fillna(False).to_numpy(dtype=bool)

    capital = float(starting_capital)
    peak = capital
    max_drawdown = 0.0
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    stopped_early = False
    gross_profit = 0.0
    gross_loss = 0.0
    wins = 0
    losses = 0
    total_commission = 0.0
    commission_per_trade = backtest_commission_per_trade(lot_size)
    slippage_points = backtest_slippage_points(slippage_ticks)
    point_size = max(0.00000001, float(cfg.get("sma_point_size", 1.0) or 1.0))
    tp_distance = max(0.0, float(cfg.get("sma_tp_points", 100.0) or 100.0)) * point_size
    sl_distance = max(0.0, float(cfg.get("sma_sl_points", 30.0) or 30.0)) * point_size
    trail_distance = max(0.0, float(cfg.get("sma_trailing_points", 0.0) or 0.0)) * point_size

    for i in range(1, len(signal_frame)):
        high = highs[i]
        low = lows[i]
        if position is None:
            if i + 1 >= len(signal_frame):
                continue
            desired_side = "LONG" if long_signals[i] else "SHORT" if short_signals[i] else None
            if desired_side == "LONG":
                entry = opens[i + 1] + slippage_points
                position = {
                    "type": "LONG",
                    "entry": entry,
                    "sl": entry - sl_distance,
                    "tp": entry + tp_distance,
                    "trail_reference": entry,
                    "entry_time": times[i + 1],
                    "entry_signal_time": times[i],
                }
            elif desired_side == "SHORT":
                entry = opens[i + 1] - slippage_points
                position = {
                    "type": "SHORT",
                    "entry": entry,
                    "sl": entry + sl_distance,
                    "tp": entry - tp_distance,
                    "trail_reference": entry,
                    "entry_time": times[i + 1],
                    "entry_signal_time": times[i],
                }
            continue

        side = position["type"]
        exit_event = realistic_bar_exit(side, high, low, position["sl"], position["tp"], slippage_points)
        if exit_event is None:
            if trail_distance > 0:
                if side == "LONG":
                    if high - position["entry"] >= trail_distance:
                        position["trail_reference"] = max(position["trail_reference"], high)
                        position["sl"] = max(position["sl"], round(position["trail_reference"] - trail_distance, 2))
                elif position["entry"] - low >= trail_distance:
                    position["trail_reference"] = min(position["trail_reference"], low)
                    position["sl"] = min(position["sl"], round(position["trail_reference"] + trail_distance, 2))
            continue

        exit_price = float(exit_event["exit_price"])
        raw_pnl = exit_price - position["entry"] if side == "LONG" else position["entry"] - exit_price
        gross_pnl = raw_pnl * lot_size
        commission = backtest_trade_cost(position["entry"], exit_price, lot_size, commission_per_trade, fee_pct_per_side)
        pnl = gross_pnl - commission
        total_commission += commission
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        if pnl > 0:
            gross_profit += pnl
            wins += 1
        else:
            gross_loss += pnl
            losses += 1
        trades.append(
            {
                "entry_time": position["entry_time"].isoformat() if hasattr(position["entry_time"], "isoformat") else str(position["entry_time"]),
                "exit_time": times[i].isoformat() if hasattr(times[i], "isoformat") else str(times[i]),
                "type": side,
                "entry_price": round(float(position["entry"]), 2),
                "exit_price": round(exit_price, 2),
                "stop_loss": round(float(position["sl"]), 2),
                "take_profit": round(float(position["tp"]), 2),
                "exit_reason": str(exit_event["exit_reason"]),
                "intrabar_stop": bool(exit_event["intrabar_stop"]),
                "same_bar_sl_tp": bool(exit_event["same_bar_sl_tp"]),
                "tp_points": round(tp_distance / point_size, 2),
                "sl_points": round(sl_distance / point_size, 2),
                "trailing_points": round(trail_distance / point_size, 2),
                "lot_size": lot_size,
                "gross_pnl": round(gross_pnl, 2),
                "commission": round(commission, 2),
                "pnl": round(pnl, 2),
                "capital": round(capital, 2),
            }
        )
        position = None
        if capital <= 0:
            stopped_early = True
            break

    net_pnl = capital - float(starting_capital)
    stats = backtest_trade_statistics(trades, float(starting_capital))
    return {
        "summary": {
            "total_trades": len(trades),
            "winning_trades": wins,
            "losing_trades": losses,
            "win_rate": round((wins / len(trades) * 100.0) if trades else 0.0, 2),
            "net_pnl": round(net_pnl, 2),
            "gross_pnl": round(net_pnl + total_commission, 2),
            "commission_per_trade": commission_per_trade,
            "total_commission": round(total_commission, 2),
            "fee_pct_per_side": fee_pct_per_side,
            "slippage_ticks": float(slippage_ticks or 0.0),
            "slippage_points": round(slippage_points, 8),
            "final_capital": round(capital, 2),
            "max_drawdown": round(max_drawdown, 2),
            "return_pct": pct_value(net_pnl, float(starting_capital)),
            "max_drawdown_pct": pct_value(max_drawdown, float(starting_capital)),
            "profit_factor": profit_factor_value(gross_profit, gross_loss),
            **stats,
            "stopped_early": stopped_early,
        },
        "trades": trades,
    }


def run_codex_backtest(
    frame: pd.DataFrame,
    cfg: dict[str, Any],
    lot_size: float,
    starting_capital: float,
    slippage_ticks: int | float = 0,
    fee_pct_per_side: float | None = None,
) -> dict[str, Any]:
    signal_frame = codex_strategy.signal_series(frame, cfg)
    opens = signal_frame["open"].to_numpy(dtype=float)
    highs = signal_frame["high"].to_numpy(dtype=float)
    lows = signal_frame["low"].to_numpy(dtype=float)
    times = signal_frame["time"].tolist()
    long_signals = signal_frame["longSignal"].to_numpy(dtype=bool)
    short_signals = signal_frame["shortSignal"].to_numpy(dtype=bool)
    if bool(cfg.get("codex_session_filter_enabled", True)) and "time" in signal_frame.columns:
        times_series = pd.to_datetime(signal_frame["time"], errors="coerce")
        if times_series.dt.tz is None:
            times_series = times_series.dt.tz_localize("Asia/Kolkata", nonexistent="shift_forward", ambiguous="NaT")
        hours = times_series.dt.tz_convert("UTC").dt.hour
        start_hour = int(cfg.get("codex_session_utc_start", 13) or 13) % 24
        end_hour = int(cfg.get("codex_session_utc_end", 21) or 21) % 24
        if start_hour < end_hour:
            allowed_session = hours.between(start_hour, end_hour - 1).fillna(False).to_numpy(dtype=bool)
        else:
            allowed_session = ((hours >= start_hour) | (hours < end_hour)).fillna(False).to_numpy(dtype=bool)
        long_signals = long_signals & allowed_session
        short_signals = short_signals & allowed_session

    capital = float(starting_capital)
    peak = capital
    max_drawdown = 0.0
    trades: list[dict[str, Any]] = []
    position: dict[str, Any] | None = None
    stopped_early = False
    gross_profit = 0.0
    gross_loss = 0.0
    wins = 0
    losses = 0
    total_commission = 0.0
    commission_per_trade = backtest_commission_per_trade(lot_size)
    slippage_points = backtest_slippage_points(slippage_ticks)
    rr = max(0.1, float(cfg.get("codex_rr", 2.8) or 2.8))
    min_sl = max(0.01, float(cfg.get("codex_min_sl_points", 35.0) or 35.0))
    max_sl = max(min_sl, float(cfg.get("codex_max_sl_points", 120.0) or 120.0))
    fixed_sl = max(min_sl, min(max_sl, float(cfg.get("codex_sl_points", 90.0) or 90.0)))

    for i in range(2, len(signal_frame) - 1):
        high = highs[i]
        low = lows[i]
        if position is None:
            desired_side = "LONG" if long_signals[i] else "SHORT" if short_signals[i] else None
            if not desired_side:
                continue
            if desired_side == "LONG":
                entry = opens[i + 1] + slippage_points
                structure_risk = max(0.0, entry - lows[i])
                risk = min(max(structure_risk if structure_risk > 0 else fixed_sl, min_sl), max_sl)
                sl = entry - risk
                tp = entry + risk * rr
            else:
                entry = opens[i + 1] - slippage_points
                structure_risk = max(0.0, highs[i] - entry)
                risk = min(max(structure_risk if structure_risk > 0 else fixed_sl, min_sl), max_sl)
                sl = entry + risk
                tp = entry - risk * rr
            position = {
                "type": desired_side,
                "entry": entry,
                "sl": sl,
                "tp": tp,
                "risk": risk,
                "entry_time": times[i + 1],
                "entry_signal_time": times[i],
            }
            continue

        side = position["type"]
        exit_event = realistic_bar_exit(side, high, low, position["sl"], position["tp"], slippage_points)
        if exit_event is None:
            continue

        exit_price = float(exit_event["exit_price"])
        raw_pnl = exit_price - position["entry"] if side == "LONG" else position["entry"] - exit_price
        gross_pnl = raw_pnl * lot_size
        commission = backtest_trade_cost(position["entry"], exit_price, lot_size, commission_per_trade, fee_pct_per_side)
        pnl = gross_pnl - commission
        total_commission += commission
        capital += pnl
        peak = max(peak, capital)
        max_drawdown = max(max_drawdown, peak - capital)
        if pnl > 0:
            gross_profit += pnl
            wins += 1
        else:
            gross_loss += pnl
            losses += 1
        trades.append(
            {
                "entry_time": position["entry_time"].isoformat() if hasattr(position["entry_time"], "isoformat") else str(position["entry_time"]),
                "exit_time": times[i].isoformat() if hasattr(times[i], "isoformat") else str(times[i]),
                "type": side,
                "entry_price": round(float(position["entry"]), 2),
                "exit_price": round(exit_price, 2),
                "stop_loss": round(float(position["sl"]), 2),
                "take_profit": round(float(position["tp"]), 2),
                "exit_reason": str(exit_event["exit_reason"]),
                "intrabar_stop": bool(exit_event["intrabar_stop"]),
                "same_bar_sl_tp": bool(exit_event["same_bar_sl_tp"]),
                "risk_points": round(float(position["risk"]), 2),
                "rr": rr,
                "lot_size": lot_size,
                "gross_pnl": round(gross_pnl, 2),
                "commission": round(commission, 2),
                "pnl": round(pnl, 2),
                "capital": round(capital, 2),
            }
        )
        position = None
        if capital <= 0:
            stopped_early = True
            break

    net_pnl = capital - float(starting_capital)
    stats = backtest_trade_statistics(trades, float(starting_capital))
    return {
        "summary": {
            "total_trades": len(trades),
            "winning_trades": wins,
            "losing_trades": losses,
            "win_rate": round((wins / len(trades) * 100.0) if trades else 0.0, 2),
            "net_pnl": round(net_pnl, 2),
            "gross_pnl": round(net_pnl + total_commission, 2),
            "commission_per_trade": commission_per_trade,
            "total_commission": round(total_commission, 2),
            "fee_pct_per_side": fee_pct_per_side,
            "slippage_ticks": float(slippage_ticks or 0.0),
            "slippage_points": round(slippage_points, 8),
            "final_capital": round(capital, 2),
            "max_drawdown": round(max_drawdown, 2),
            "return_pct": pct_value(net_pnl, float(starting_capital)),
            "max_drawdown_pct": pct_value(max_drawdown, float(starting_capital)),
            "profit_factor": profit_factor_value(gross_profit, gross_loss),
            **stats,
            "stopped_early": stopped_early,
        },
        "trades": trades,
    }


def run_btcusd_backtest(
    strategy: str,
    from_date: str | None,
    to_date: str | None,
    starting_capital: float,
    slippage_ticks: int | float = 0,
    fee_pct_per_side: float | None = None,
) -> dict[str, Any]:
    frame = load_saved_btcusd_candles(from_date, to_date)
    if frame.empty:
        return {"summary": {"total_trades": 0, "error": "No saved BTCUSD M1 candle data for the selected dates."}, "trades": []}
    cfg = dict(config)
    lot_size = backtest_lot_size()
    if strategy == "kattyy":
        strategy_params = kattyy_backtest_params(cfg)
        exit_params = backtest_exit_params(cfg)
        managed = run_kattyy_managed_exit_backtest(
            frame,
            strategy_params,
            exit_params,
            lot_size,
            starting_capital,
            slippage_ticks=slippage_ticks,
            fee_pct_per_side=fee_pct_per_side,
        )
        managed["summary"].update(
            {
                "symbol": "BTCUSD",
                "strategy": strategy,
                "from_date": from_date,
                "to_date": to_date,
                "starting_capital": round(float(starting_capital), 2),
                "lot_size": lot_size,
                "candles": len(frame),
                "kattyy_params": strategy_params,
                "exit_params": exit_params,
            }
        )
        return managed
    if strategy == "codex":
        managed = run_codex_backtest(
            frame,
            cfg,
            lot_size,
            starting_capital,
            slippage_ticks=slippage_ticks,
            fee_pct_per_side=fee_pct_per_side,
        )
        managed["summary"].update(
            {
                "symbol": "BTCUSD",
                "strategy": strategy,
                "from_date": from_date,
                "to_date": to_date,
                "starting_capital": round(float(starting_capital), 2),
                "lot_size": lot_size,
                "candles": len(frame),
                "codex_params": {k: cfg.get(k) for k in cfg if k.startswith("codex_")},
            }
        )
        return managed
    if strategy == "sma50":
        managed = run_sma50_backtest(
            frame,
            cfg,
            lot_size,
            starting_capital,
            slippage_ticks=slippage_ticks,
            fee_pct_per_side=fee_pct_per_side,
        )
        managed["summary"].update(
            {
                "symbol": "BTCUSD",
                "strategy": strategy,
                "from_date": from_date,
                "to_date": to_date,
                "starting_capital": round(float(starting_capital), 2),
                "lot_size": lot_size,
                "candles": len(frame),
                "sma_params": {k: cfg.get(k) for k in cfg if k.startswith("sma_")},
            }
        )
        return managed
    if strategy in ("kattyy", "adaptive_supertrend"):
        raw = adaptive_supertrend_strategy.backtest(
            frame,
            atr_length=int(cfg.get("adaptive_st_atr_length", 10)),
            supertrend_factor=float(cfg.get("adaptive_st_supertrend_factor", 3.0)),
            training_period=int(cfg.get("adaptive_st_training_period", 100)),
            high_vol_percentile=float(cfg.get("adaptive_st_high_vol_percentile", 0.75)),
            medium_vol_percentile=float(cfg.get("adaptive_st_medium_vol_percentile", 0.50)),
            low_vol_percentile=float(cfg.get("adaptive_st_low_vol_percentile", 0.25)),
            initial_capital=starting_capital,
        )
        capital = float(starting_capital)
        peak = capital
        max_drawdown = 0.0
        trades = []
        stopped_early = False
        commission_per_trade = backtest_commission_per_trade(lot_size)
        total_commission = 0.0
        for idx, trade in enumerate(raw.get("trades", []), start=1):
            raw_pnl = float(trade.get("pnl", trade.get("PnL", 0.0)) or 0.0)
            gross_pnl = raw_pnl * lot_size
            commission = commission_per_trade
            pnl = gross_pnl - commission
            total_commission += commission
            capital += pnl
            peak = max(peak, capital)
            max_drawdown = max(max_drawdown, peak - capital)
            trades.append(
                {
                    "entry_time": trade.get("entry_time") or trade.get("time") or "",
                    "exit_time": trade.get("exit_time") or trade.get("time") or "",
                    "type": trade.get("type") or trade.get("Type") or "",
                    "entry_price": round(float(trade.get("entry", trade.get("Entry", 0.0)) or 0.0), 2),
                    "exit_price": round(float(trade.get("exit", trade.get("Exit", 0.0)) or 0.0), 2),
                    "lot_size": lot_size,
                    "gross_pnl": round(gross_pnl, 2),
                    "commission": round(commission, 2),
                    "pnl": round(pnl, 2),
                    "capital": round(capital, 2),
                }
            )
            if capital <= 0:
                stopped_early = True
                break
        wins = sum(1 for trade in trades if float(trade["pnl"]) > 0)
        losses = sum(1 for trade in trades if float(trade["pnl"]) < 0)
        net_pnl = capital - float(starting_capital)
        return {
            "summary": {
                "symbol": "BTCUSD",
                "strategy": strategy,
                "from_date": from_date,
                "to_date": to_date,
                "starting_capital": round(float(starting_capital), 2),
                "lot_size": lot_size,
                "total_trades": len(trades),
                "winning_trades": wins,
                "losing_trades": losses,
                "net_pnl": round(net_pnl, 2),
                "gross_pnl": round(net_pnl + total_commission, 2),
                "commission_per_trade": commission_per_trade,
                "total_commission": round(total_commission, 2),
                "final_capital": round(capital, 2),
                "max_drawdown": round(max_drawdown, 2),
                "return_pct": pct_value(net_pnl, float(starting_capital)),
                "max_drawdown_pct": pct_value(max_drawdown, float(starting_capital)),
                "stopped_early": stopped_early,
                "candles": len(frame),
            },
            "trades": trades,
        }

    capital = float(starting_capital)
    peak = capital
    max_drawdown = 0.0
    position: dict[str, Any] | None = None
    trades: list[dict[str, Any]] = []
    stopped_early = False
    commission_per_trade = backtest_commission_per_trade(lot_size)
    total_commission = 0.0
    min_history = max(50, int(cfg.get("adaptive_st_training_period", 100)), int(cfg.get("kattyy_trend_period", 200)))
    for idx in range(min_history, len(frame)):
        window = frame.iloc[: idx + 1].copy()
        signal = strategy_signal_for_backtest(strategy, window, cfg)
        row = frame.iloc[idx]
        price = float(row["close"])
        local_time = row["time"].isoformat()
        desired_side = "BUY" if signal == "buy" else "SELL" if signal == "sell" else None
        if not desired_side:
            continue
        if position and position["type"] == desired_side:
            continue
        if position:
            raw_pnl = price - position["entry_price"] if position["type"] == "BUY" else position["entry_price"] - price
            gross_pnl = raw_pnl * lot_size
            commission = commission_per_trade
            pnl = gross_pnl - commission
            total_commission += commission
            capital += pnl
            peak = max(peak, capital)
            max_drawdown = max(max_drawdown, peak - capital)
            trades.append(
                {
                    "entry_time": position["entry_time"],
                    "exit_time": local_time,
                    "type": position["type"],
                    "entry_price": round(position["entry_price"], 2),
                    "exit_price": round(price, 2),
                    "lot_size": lot_size,
                    "gross_pnl": round(gross_pnl, 2),
                    "commission": round(commission, 2),
                    "pnl": round(pnl, 2),
                    "capital": round(capital, 2),
                }
            )
            if capital <= 0:
                stopped_early = True
                break
        position = {"type": desired_side, "entry_price": price, "entry_time": local_time}
    wins = sum(1 for trade in trades if float(trade["pnl"]) > 0)
    losses = sum(1 for trade in trades if float(trade["pnl"]) < 0)
    net_pnl = capital - float(starting_capital)
    return {
        "summary": {
            "symbol": "BTCUSD",
            "strategy": strategy,
            "from_date": from_date,
            "to_date": to_date,
            "starting_capital": round(float(starting_capital), 2),
            "lot_size": lot_size,
            "total_trades": len(trades),
            "winning_trades": wins,
            "losing_trades": losses,
            "net_pnl": round(net_pnl, 2),
            "gross_pnl": round(net_pnl + total_commission, 2),
            "commission_per_trade": commission_per_trade,
            "total_commission": round(total_commission, 2),
            "final_capital": round(capital, 2),
            "max_drawdown": round(max_drawdown, 2),
            "return_pct": pct_value(net_pnl, float(starting_capital)),
            "max_drawdown_pct": pct_value(max_drawdown, float(starting_capital)),
            "stopped_early": stopped_early,
            "candles": len(frame),
        },
        "trades": trades,
        }


def run_btcusd_backtest_sensitivity(
    strategy: str,
    from_date: str | None,
    to_date: str | None,
    starting_capital: float,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    fee_cases: list[tuple[str, float | None]] = [
        ("existing", None),
        ("0.02%", 0.02),
        ("0.04%", 0.04),
        ("0.06%", 0.06),
    ]
    for slippage_ticks in (0, 1, 2):
        for fee_label, fee_pct in fee_cases:
            result = run_btcusd_backtest(
                strategy,
                from_date,
                to_date,
                starting_capital,
                slippage_ticks=slippage_ticks,
                fee_pct_per_side=fee_pct,
            )
            summary = result.get("summary", {})
            rows.append(
                {
                    "slippage_ticks": slippage_ticks,
                    "fee_model": fee_label,
                    "total_trades": summary.get("total_trades", 0),
                    "win_rate": summary.get("win_rate", 0.0),
                    "net_pnl": summary.get("net_pnl", 0.0),
                    "profit_factor": summary.get("profit_factor", 0.0),
                    "max_drawdown": summary.get("max_drawdown", 0.0),
                    "expectancy": summary.get("expectancy", 0.0),
                    "avg_win": summary.get("avg_win", 0.0),
                    "avg_loss": summary.get("avg_loss", 0.0),
                    "sharpe": summary.get("sharpe", 0.0),
                }
            )
    return rows


def refresh_market_symbol(symbol: str, auto_trade: bool = False) -> dict[str, Any]:
    symbol = selected_symbol_or_default(symbol)
    market_state: dict[str, Any] = {
        "symbol": symbol,
        "price": None,
        "bid": None,
        "ask": None,
        "positions": [],
        "open_position": None,
        "paper_position": None,
        "signals": {
            "strategy": "ema",
            "strategy_label": "EMA / RSI",
            "ema": {"signal": "neutral"},
            "rsi": {"signal": "neutral"},
            "combined": "neutral",
            "reason": "waiting",
        },
        "trailing_reports": [],
        "last_trailing_report": None,
        "paper_pnl": paper_pnl_for(symbol),
        "last_error": None,
        "blocked_reason": None,
        "trade_allowed": None,
        "trade_status_error": None,
    }
    try:
        tick = latest_tick(symbol)
        df = candles(symbol, strategy_timeframe(), strategy_candle_count())
        positions = positions_snapshot(symbol)
        if auto_trade:
            active_positions = positions_snapshot(None)
            active_ids = {str(pos.get("id")) for pos in active_positions if pos.get("id") is not None}
            sync_missing_live_exits(read_trade_store(), active_ids=active_ids)
        signal = calculate_signal(df, symbol)
        record_trade_signal(signal, df, symbol)
        trade_allowed, trade_status_error = mt5_terminal_trade_status()
        if trailing_enabled():
            prune_trail_marks([pos.get("id") for pos in positions])
        else:
            with state_lock:
                bot_state["trail_marks"] = {}
        trail_reports = []
        for pos in positions:
            report = live_trail_position(pos, tick)
            trail_reports.append({**report, "position_id": pos.get("id"), "symbol": pos.get("symbol")})
        paper_manage(tick, symbol)
        if auto_trade:
            maybe_trade(signal, tick, positions, symbol)
        positions = positions_snapshot(symbol)
        market_state.update(
            {
                "price": tick["ask"],
                "bid": tick["bid"],
                "ask": tick["ask"],
                "positions": positions,
                "open_position": positions[0] if positions else paper_position_for(symbol),
                "paper_position": paper_position_for(symbol),
                "signals": signal,
                "trailing_reports": trail_reports,
                "last_trailing_report": trail_reports[-1] if trail_reports else None,
                "paper_pnl": paper_pnl_for(symbol),
                "trade_allowed": trade_allowed,
                "trade_status_error": trade_status_error,
            }
        )
        if config.get("mode") == "live" and not trade_allowed:
            market_state["blocked_reason"] = trade_status_error
    except Exception as exc:
        market_state["last_error"] = str(exc)
    return market_state


def preview_market_symbol(symbol: str) -> dict[str, Any]:
    symbol = selected_symbol_or_default(symbol)
    market_state: dict[str, Any] = {
        "symbol": symbol,
        "price": None,
        "bid": None,
        "ask": None,
        "positions": positions_snapshot(symbol),
        "open_position": None,
        "paper_position": paper_position_for(symbol),
        "signals": {
            "strategy": "ema",
            "strategy_label": "EMA / RSI",
            "ema": {"signal": "neutral"},
            "rsi": {"signal": "neutral"},
            "combined": "neutral",
            "reason": "waiting",
        },
        "trailing_reports": [],
        "last_trailing_report": None,
        "paper_pnl": paper_pnl_for(symbol),
        "last_error": None,
        "blocked_reason": None,
        "trade_allowed": None,
        "trade_status_error": None,
    }
    try:
        tick = latest_tick(symbol)
        df = candles(symbol, strategy_timeframe(), strategy_candle_count())
        signal = calculate_signal(df, symbol)
        record_trade_signal(signal, df, symbol)
        positions = market_state["positions"]
        market_state.update(
            {
                "price": tick["ask"],
                "bid": tick["bid"],
                "ask": tick["ask"],
                "open_position": positions[0] if positions else paper_position_for(symbol),
                "signals": signal,
                "paper_pnl": paper_pnl_for(symbol),
            }
        )
    except Exception as exc:
        market_state["last_error"] = str(exc)
    return market_state


def refresh_once(auto_trade: bool = False) -> dict[str, Any]:
    ok, err = mt5_connect()
    if not ok:
        raise RuntimeError(err)
    try:
        symbols = configured_run_symbols()
        market_states = {symbol: refresh_market_symbol(symbol, auto_trade=auto_trade) for symbol in symbols}
        account = account_snapshot()
        all_positions = positions_snapshot()
        default_view = selected_symbol_or_default(config.get("symbol", "BTCUSD"))
        default_market = market_states.get(default_view) or next(iter(market_states.values()), {})
        market_errors = [m.get("last_error") for m in market_states.values() if m.get("last_error")]
        with state_lock:
            bot_state.update(
                {
                    "symbol": default_view,
                    "run_scope": config.get("run_scope", default_view),
                    "strategy_mode": str(config.get("strategy_mode", "ema")).lower(),
                    "price": default_market.get("price"),
                    "bid": default_market.get("bid"),
                    "ask": default_market.get("ask"),
                    "account": account,
                    "positions": default_market.get("positions", []),
                    "positions_all": all_positions,
                    "open_position": default_market.get("open_position"),
                    "paper_position": default_market.get("paper_position"),
                    "paper_positions": {sym: market_states[sym].get("paper_position") for sym in market_states if market_states[sym].get("paper_position")},
                    "paper_pnl_by_symbol": {sym: market_states[sym].get("paper_pnl", 0.0) for sym in market_states},
                    "paper_pnl": round(sum(float(market_states[sym].get("paper_pnl", 0.0) or 0.0) for sym in market_states), 2),
                    "signals": default_market.get("signals", {}),
                    "trailing_reports": default_market.get("trailing_reports", []),
                    "last_trailing_report": default_market.get("last_trailing_report"),
                    "last_update": utc_now(),
                    "last_error": market_errors[0] if market_errors else None,
                    "blocked_reason": None,
                    "trade_allowed": default_market.get("trade_allowed"),
                    "trade_status_error": default_market.get("trade_status_error"),
                    "markets": market_states,
                }
            )
        if config.get("mode") == "live" and any(not m.get("trade_allowed", True) for m in market_states.values()):
            with state_lock:
                bot_state["blocked_reason"] = next((m.get("trade_status_error") for m in market_states.values() if not m.get("trade_allowed", True)), None)
        return bot_state
    finally:
        pass


def build_view_state(view_symbol: str) -> dict[str, Any]:
    symbol = normalize_market_symbol(view_symbol)
    server_time_ist = india_now().isoformat(timespec="seconds")
    dashboard_atr = refresh_dashboard_atr()
    markets = bot_state.get("markets", {}) or {}
    if symbol == "BOTH":
        combined = dict(bot_state)
        combined["view_symbol"] = "BOTH"
        combined["symbol"] = "BOTH"
        combined["dashboard_atr"] = dashboard_atr
        combined["server_time_ist"] = server_time_ist
        combined["markets"] = {
            sym: (markets.get(sym) or preview_market_symbol(sym))
            for sym in MARKET_SYMBOLS
        }
        combined["positions"] = bot_state.get("positions_all", bot_state.get("positions", []))
        return combined
    market = markets.get(symbol) or (preview_market_symbol(symbol) if symbol in MARKET_SYMBOLS else {})
    combined = dict(bot_state)
    combined.update(market)
    combined["view_symbol"] = symbol
    combined["symbol"] = symbol
    combined["markets"] = {
        sym: (markets.get(sym) or preview_market_symbol(sym))
        for sym in MARKET_SYMBOLS
    }
    combined["paper_position"] = market.get("paper_position")
    combined["paper_pnl"] = market.get("paper_pnl", 0.0)
    combined["dashboard_atr"] = dashboard_atr
    combined["server_time_ist"] = server_time_ist
    return combined


def maybe_trade(signal: dict[str, Any], tick: dict[str, Any], positions: list[dict[str, Any]], symbol: str) -> None:
    if stop_event.is_set():
        return
    if not signal.get("atr_ok", True):
        return
    desired = signal.get("combined")
    if desired not in ("buy", "sell"):
        return
    is_liquidity = str(signal.get("strategy") or config.get("strategy_mode") or "").lower() == "liquidity_sweep"
    if is_liquidity:
        allowed, time_reason = liquidity_sweep_strategy.time_filter_status(dt.datetime.now(dt.timezone.utc), config)
        if not allowed:
            signal["raw_combined"] = desired
            signal["combined"] = "neutral"
            signal["trade_gate"] = "blocked"
            signal["trade_blocked_message"] = f"Signal detected but trade blocked: {time_reason}; no order was sent."
            signal["reason"] = f"{signal.get('signal_reason') or signal.get('reason')}. {signal['trade_blocked_message']}"
            signal["signal_reason"] = signal["reason"]
            return
    daily_loss = daily_stop_loss_status()
    if daily_loss["blocked"]:
        reason = (
            f"Daily stop-loss limit reached: ${daily_loss['loss_usd']:.2f} / "
            f"${daily_loss['limit_usd']:.2f}; trading resumes at 12:00 AM IST"
        )
        signal["raw_combined"] = desired
        signal["combined"] = "neutral"
        signal["trade_gate"] = "blocked"
        signal["trade_blocked_message"] = reason
        signal["reason"] = reason
        return
    signal_key = signal.get("notification_key") if is_liquidity else None
    with state_lock:
        consumed = bot_state.setdefault("liquidity_consumed_signal_keys", [])
        if signal_key and signal_key in consumed:
            return

    def consume_liquidity_signal() -> None:
        if not signal_key:
            return
        with state_lock:
            keys = bot_state.setdefault("liquidity_consumed_signal_keys", [])
            if signal_key not in keys:
                keys.append(signal_key)
                del keys[:-200]

    side = "BUY" if desired == "buy" else "SELL"

    def annotate_execution(message: str) -> None:
        reason = str(signal.get("signal_reason") or signal.get("reason") or "Signal confirmed").rstrip(".")
        signal["signal_reason"] = f"{reason}. Execution: {message}. Daily stop-loss limit was not reached."
        signal["reason"] = signal["signal_reason"]

    if str(signal.get("strategy") or config.get("strategy_mode") or "").lower() == "kattyy" and str(config.get("kattyy_entry_mode", "none")) == "pullback_level":
        desired_lock_side = "LONG" if side == "BUY" else "SHORT"
        with state_lock:
            lock = bot_state.get("kattyy_reentry_lock")
        lock_side = lock.get("side") if isinstance(lock, dict) else None
        if lock_side == desired_lock_side:
            last_low = float(signal.get("last_low") or 0.0)
            last_high = float(signal.get("last_high") or 0.0)
            upper_threshold = float(signal.get("upper_threshold") or 0.0)
            lower_threshold = float(signal.get("lower_threshold") or 0.0)
            reset_ok = (desired_lock_side == "LONG" and last_low <= upper_threshold) or (desired_lock_side == "SHORT" and last_high >= lower_threshold)
            if not reset_ok:
                return
            with state_lock:
                bot_state["kattyy_reentry_lock"] = None
    live_position_sides = {str(pos.get("type", "")).upper() for pos in positions}
    paper_position = paper_position_for(symbol)
    paper_side = str(paper_position.get("type", "")).upper() if paper_position and paper_position.get("status") == "open" else None
    hold_until_exit = str(signal.get("strategy") or config.get("strategy_mode") or "").lower() == "kattyy"
    if config.get("mode") == "live":
        if not positions:
            if is_liquidity:
                annotate_execution(f"no open position existed; opened {side} {symbol_volume(symbol)} lot")
            live_enter(side, tick, symbol, signal)
            consume_liquidity_signal()
            mark_sma_rsi_signal_consumed(signal, symbol)
            return
        if hold_until_exit:
            return
        if len(live_position_sides) == 1 and next(iter(live_position_sides)) == side:
            consume_liquidity_signal()
            return
        if is_liquidity:
            previous_side = next(iter(live_position_sides)) if len(live_position_sides) == 1 else "existing"
            annotate_execution(f"closed the existing {previous_side} position and opened {side} {symbol_volume(symbol)} lot on the opposite signal")
        close_results = close_live_positions(symbol)
        failed = [result for result in close_results if not result.get("closed")]
        if failed:
            raise RuntimeError(f"Failed to reverse position: {failed}")
        live_enter(side, tick, symbol, signal)
        consume_liquidity_signal()
        mark_sma_rsi_signal_consumed(signal, symbol)
    else:
        if not paper_position:
            if is_liquidity:
                annotate_execution(f"no open paper position existed; opened {side} {symbol_volume(symbol)} lot")
            paper_enter(side, tick, symbol, signal)
            consume_liquidity_signal()
            mark_sma_rsi_signal_consumed(signal, symbol)
            return
        if hold_until_exit:
            return
        if paper_side == side:
            consume_liquidity_signal()
            return
        if is_liquidity:
            annotate_execution(f"closed the existing paper {paper_side} position and opened {side} {symbol_volume(symbol)} lot on the opposite signal")
        if paper_exit_now(symbol, tick) is None:
            raise RuntimeError("Failed to close paper position before reversal")
        paper_enter(side, tick, symbol, signal)
        consume_liquidity_signal()
        mark_sma_rsi_signal_consumed(signal, symbol)


def bot_loop() -> None:
    with state_lock:
        bot_state["running"] = True
        bot_state["status"] = "running"
    while not stop_event.is_set():
        try:
            refresh_once(auto_trade=True)
        except Exception as exc:
            with state_lock:
                bot_state["last_error"] = str(exc)
                bot_state["status"] = "error"
        time.sleep(max(1, int(config.get("poll_seconds", 3))))
    with state_lock:
        bot_state["running"] = False
        bot_state["status"] = "stopped"


@app.route("/")
def index():
    return render_template("index.html")


signal_history_store = SignalHistory(LOGS_DIR / "trade_signals.sqlite3")


def record_trade_signal(signal, frame, symbol):
    """Observe existing detector output before execution gates can change it."""
    try:
        candle_time = None
        if frame is not None and not frame.empty and "time" in frame:
            index = -1 if signal.get("strategy") == "ema" or len(frame) == 1 else -2
            candle_time = frame.iloc[index]["time"]
        signal_history_store.record(signal, symbol, config.get("strategy_mode"),
                                    strategy_timeframe(), config.get("mode"), candle_time)
    except Exception as exc:
        # Audit I/O must never interrupt protection or order handling.
        signal_history_store.last_error = "Signal history write failed: " + str(exc)


@app.get("/api/signal_history")
def api_signal_history():
    try:
        symbol = request.args.get("symbol") or None
        if symbol in ("BOTH", "ALL"):
            symbol = None
        result = signal_history_store.page(
            page=int(request.args.get("page", 1)), page_size=int(request.args.get("page_size", 50)),
            symbol=symbol, strategy=request.args.get("strategy") or None,
            side=request.args.get("side") or None)
        return jsonify({"ok": True, **result})
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except Exception:
        return jsonify({"ok": False, "error": "Signal history is unavailable; check disk access."}), 503

@app.get("/api/monitor/state")
def api_monitor_state():
    """Serve the trading loop's cached state without journal work or MT5 calls."""
    symbol = requested_view_symbol()
    fields = ("running", "status", "mode", "run_scope", "strategy_mode", "last_update",
              "account", "positions", "positions_all", "paper_positions", "paper_position",
              "daily_stop_loss", "last_error", "blocked_reason", "trade_status_error")
    with state_lock:
        state = {field: bot_state.get(field) for field in fields}
        market = (bot_state.get("markets") or {}).get(symbol) or {}
        for field in ("bid", "ask", "price", "signals"):
            state[field] = market.get(field, bot_state.get(field))
    # The dashboard may poll while trading is idle. An old broker snapshot
    # must not be treated as fresh merely because the HTTP endpoint responded.
    account = state.get("account")
    if not isinstance(account, dict):
        account = {}
    state["account"] = {field: account[field] for field in
                        ("balance", "equity", "profit", "free_margin", "currency") if field in account}
    try:
        captured = dt.datetime.fromisoformat(str(state["last_update"]))
        age = (dt.datetime.now(dt.timezone.utc) - captured).total_seconds()
        state["account"]["stale"] = not account or not 0 <= age <= 45
    except (TypeError, ValueError):
        state["account"]["stale"] = True
    return jsonify(ok=True, state=state)


@app.get("/api/state")
def api_state():
    page = request.args.get("page", 1, type=int)
    page_size = request.args.get("page_size", TRADE_LOG_PAGE_SIZE, type=int)
    view_symbol = requested_view_symbol()
    view_state = build_view_state(view_symbol)
    trade_page = trade_page_response(page, page_size, symbol=view_symbol)
    return jsonify({"ok": True, "version": APP_VERSION, "state": view_state, "markets": view_state.get("markets", {}), "config": public_config(), "trade_page": trade_page, "trades": trade_page["items"]})


@app.post("/api/refresh")
def api_refresh():
    try:
        page = request.args.get("page", 1, type=int)
        page_size = request.args.get("page_size", TRADE_LOG_PAGE_SIZE, type=int)
        view_symbol = requested_view_symbol()
        refresh_once(auto_trade=False)
        view_state = build_view_state(view_symbol)
        trade_page = trade_page_response(page, page_size, symbol=view_symbol)
        return jsonify({"ok": True, "state": view_state, "markets": view_state.get("markets", {}), "config": public_config(), "trade_page": trade_page, "trades": trade_page["items"]})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/api/start")
def api_start():
    global bot_thread
    if bot_thread and bot_thread.is_alive():
        return jsonify({"ok": True, "message": "Already running"})
    stop_event.clear()
    bot_thread = threading.Thread(target=bot_loop, daemon=True)
    bot_thread.start()
    return jsonify({"ok": True})


@app.post("/api/stop")
def api_stop():
    try:
        exit_result = stop_and_exit_positions()
        view_symbol = requested_view_symbol()
        view_state = build_view_state(view_symbol)
        trade_page = trade_page_response(1, TRADE_LOG_PAGE_SIZE, symbol=view_symbol)
        return jsonify({"ok": True, "exit_result": exit_result, "state": view_state, "markets": view_state.get("markets", {}), "config": public_config(), "trade_page": trade_page, "trades": trade_page["items"]})
    except Exception as exc:
        stop_event.set()
        with state_lock:
            bot_state["running"] = False
            bot_state["status"] = "stopped"
            bot_state["last_error"] = str(exc)
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/trades")
def api_trades():
    try:
        page = request.args.get("page", 1, type=int)
        page_size = request.args.get("page_size", TRADE_LOG_PAGE_SIZE, type=int)
        view_symbol = requested_view_symbol()
        return jsonify({"ok": True, **trade_page_response(page, page_size, symbol=view_symbol)})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/news")
def api_news():
    try:
        force = request.args.get("force", "false").lower() in {"1", "true", "yes"}
        return jsonify(fetch_today_market_news(force=force))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.post("/api/backtest")
def api_backtest():
    body = request.get_json(force=True) or {}
    strategy = str(body.get("strategy") or config.get("strategy_mode") or "ema").lower()
    if strategy not in ("ema", "kattyy", "codex", "sma50", "adaptive_supertrend", "ml"):
        return jsonify({"ok": False, "error": "Unknown strategy"}), 400
    try:
        capital_value = body.get("starting_capital", 1000.0)
        starting_capital = float(capital_value if capital_value not in (None, "") else 1000.0)
        if starting_capital < 0:
            raise RuntimeError("Starting capital must be 0 or greater")
        result = run_btcusd_backtest(
            strategy=strategy,
            from_date=body.get("from_date") or None,
            to_date=body.get("to_date") or None,
            starting_capital=starting_capital,
            slippage_ticks=float(body.get("slippage_ticks", 0) or 0),
            fee_pct_per_side=float(body["fee_pct_per_side"]) if body.get("fee_pct_per_side") not in (None, "") else None,
        )
        if bool(body.get("include_sensitivity", False)):
            result["sensitivity"] = run_btcusd_backtest_sensitivity(
                strategy=strategy,
                from_date=body.get("from_date") or None,
                to_date=body.get("to_date") or None,
                starting_capital=starting_capital,
            )
        return jsonify({"ok": True, **result})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


def tick_row_count(path: Path) -> int:
    try:
        with path.open("r", encoding="utf-8", newline="") as file:
            reader = csv.reader(file)
            next(reader, None)
            return sum(1 for row in reader if row)
    except (OSError, UnicodeError, csv.Error):
        return 0


@app.get("/api/market_data_status")
def api_market_data_status():
    candle_path = candle_csv_path("BTCUSD", "M1")
    return jsonify(
        {
            "ok": True,
            "tick_csv": str(TICK_CSV_FILE),
            "candle_csv": str(candle_path),
            "tick_rows": tick_row_count(TICK_CSV_FILE),
            "candle_rows": max(0, len(read_candle_rows(candle_path))),
            "tick_worker": bool(tick_thread and tick_thread.is_alive()),
            "candle_worker": bool(candle_thread and candle_thread.is_alive()),
        }
    )


@app.post("/api/config")
def api_config():
    body = request.get_json(force=True) or {}
    allowed = set(DEFAULT_CONFIG.keys())
    for key, value in body.items():
        if key in allowed:
            if key == "vantage_password" and value in (None, ""):
                continue
            if key == "sma_blocked_entry_hours_ist":
                value = sanitize_sma_blocked_entry_hours(value)
            config[key] = value
    config["mode"] = "live" if config.get("mode") == "live" else "paper"
    config["symbol"] = normalize_market_symbol(config.get("symbol", "BTCUSD"))
    config["run_scope"] = normalize_market_symbol(config.get("run_scope") or config.get("symbol") or "BTCUSD")
    config["candle_timeframe"] = normalize_timeframe(config.get("candle_timeframe"), "M1")
    config["sma_timeframe"] = normalize_timeframe(config.get("sma_timeframe") or config.get("candle_timeframe"), "M1")
    config["liquidity_timeframe"] = "M3"
    save_config()
    with state_lock:
        bot_state["mode"] = config["mode"]
        bot_state["symbol"] = config["symbol"]
        bot_state["run_scope"] = config.get("run_scope", config.get("symbol", "BTCUSD"))
        bot_state["strategy_mode"] = str(config.get("strategy_mode", "ema")).lower()
    return jsonify({"ok": True, "message": "Settings saved", "config": public_config()})


def open_or_focus_windows_app(exe_path: Path) -> dict[str, Any]:
    ps_path = str(exe_path).replace("'", "''")
    ps_script = """
$ErrorActionPreference = 'Stop'
$path = '{PATH}'
$processName = [System.IO.Path]::GetFileNameWithoutExtension($path)
$proc = Get-Process -Name $processName -ErrorAction SilentlyContinue |
  Where-Object { try { $_.Path -eq $path -and $_.MainWindowHandle -ne 0 } catch { $false } } |
  Select-Object -First 1
$launched = $false
if (-not $proc) {
  $proc = Start-Process -FilePath $path -WorkingDirectory (Split-Path -Parent $path) -PassThru
  $launched = $true
}
$handle = [IntPtr]::Zero
for ($i = 0; $i -lt 20; $i++) {
  Start-Sleep -Milliseconds 300
  if ($proc) { $proc.Refresh() }
  if ($proc -and $proc.MainWindowHandle -ne 0) {
    $handle = $proc.MainWindowHandle
    break
  }
  $found = Get-Process -Name $processName -ErrorAction SilentlyContinue |
    Where-Object { try { $_.Path -eq $path -and $_.MainWindowHandle -ne 0 } catch { $false } } |
    Select-Object -First 1
  if ($found) {
    $proc = $found
    $handle = $proc.MainWindowHandle
    break
  }
}
if ($handle -ne [IntPtr]::Zero) {
  Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class Win32Window {
  [DllImport("user32.dll")]
  public static extern bool ShowWindowAsync(IntPtr hWnd, int nCmdShow);
  [DllImport("user32.dll")]
  public static extern bool SetForegroundWindow(IntPtr hWnd);
}
'@
  [Win32Window]::ShowWindowAsync($handle, 9) | Out-Null
  [Win32Window]::SetForegroundWindow($handle) | Out-Null
}
[pscustomobject]@{
  launched = $launched
  focused = ($handle -ne [IntPtr]::Zero)
  pid = if ($proc) { $proc.Id } else { $null }
  title = if ($proc) { $proc.MainWindowTitle } else { '' }
  path = $path
} | ConvertTo-Json -Compress
""".replace("{PATH}", ps_path)
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True,
        text=True,
        timeout=12,
    )
    if completed.returncode != 0:
        raise RuntimeError((completed.stderr or completed.stdout or "Unable to launch terminal").strip())
    output = (completed.stdout or "").strip()
    return json.loads(output) if output else {"launched": False, "focused": False, "path": str(exe_path)}


@app.post("/api/open_vantage")
def api_open_vantage():
    url = str(config.get("vantage_web_trade_url") or DEFAULT_CONFIG["vantage_web_trade_url"]).strip()
    creds = mt5_credentials()
    path = str(creds.get("path") or "").strip()
    launched_terminal = False
    focused_terminal = False
    terminal_title = ""
    launch_error = None

    if path:
        try:
            term_path = Path(path)
            if not term_path.exists():
                raise FileNotFoundError(f"MT5 terminal not found at {term_path}")
            launch_result = open_or_focus_windows_app(term_path)
            launched_terminal = bool(launch_result.get("launched") or launch_result.get("focused"))
            focused_terminal = bool(launch_result.get("focused"))
            terminal_title = str(launch_result.get("title") or "")
        except Exception as exc:
            launch_error = str(exc)

    if not launched_terminal and not url:
        return jsonify({
            "ok": False,
            "error": launch_error or "Set MT5 Path or Vantage Web Trade URL in Settings first.",
        }), 400

    if focused_terminal and url:
        message = "Vantage terminal opened. Web trade opened."
    elif focused_terminal:
        message = "Vantage terminal opened."
    elif launched_terminal and url:
        message = "Vantage terminal launch requested. Web trade opened."
    elif launched_terminal:
        message = "Vantage terminal launch requested."
    else:
        message = "Vantage web trade opened."

    response = {
        "ok": True,
        "url": url,
        "terminal_path": path,
        "terminal_launched": launched_terminal,
        "terminal_focused": focused_terminal,
        "terminal_title": terminal_title,
        "message": message,
    }
    if launch_error:
        response["terminal_error"] = launch_error
    return jsonify(response)


@app.post("/api/manual_order")
def api_manual_order():
    body = request.get_json(force=True) or {}
    side = str(body.get("type", "BUY")).upper()
    if side not in ("BUY", "SELL"):
        return jsonify({"ok": False, "error": "type must be BUY or SELL"}), 400
    try:
        ok, err = mt5_connect()
        if not ok:
            raise RuntimeError(err)
        symbol = normalize_market_symbol(body.get("symbol") or request.args.get("symbol") or requested_view_symbol())
        if symbol == "BOTH":
            raise RuntimeError("Select BTCUSD or XAUUSD before placing a manual order")
        tick = latest_tick(symbol)
        trade = live_enter(side, tick, symbol) if config.get("mode") == "live" else paper_enter(side, tick, symbol)
        return jsonify({"ok": True, "trade": trade})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.get("/api/candles")
def api_candles():
    try:
        ok, err = mt5_connect()
        if not ok:
            raise RuntimeError(err)
        symbol = requested_view_symbol()
        if symbol == "BOTH":
            symbol = configured_run_symbols()[0] if configured_run_symbols() else "BTCUSD"
        timeframe = str(request.args.get("timeframe") or strategy_timeframe()).upper()
        if timeframe not in TIMEFRAMES:
            return jsonify({"ok": False, "error": "Unsupported chart timeframe"}), 400
        count = max(120, min(1200, request.args.get("count", 400, type=int) or 400))
        df = candles(symbol, timeframe, count)
        offset = float(config.get("mt5_server_utc_offset_hours", 3) or 0)
        rows = [
            {
                "time": row.time.isoformat(),
                "open": float(row.open),
                "high": float(row.high),
                "low": float(row.low),
                "close": float(row.close),
                "volume": float(getattr(row, "tick_volume", 0)),
                "epoch": int(row.time.timestamp() - offset * 3600),
            }
            for row in df.tail(count).itertuples()
        ]
        return jsonify({"ok": True, "candles": rows, "symbol": symbol, "display_symbol": symbol, "timeframe": timeframe,
                        "server_utc_offset_hours": offset, "display_timezone": "Asia/Kolkata", "volume_type": "tick",
                        "quantity_unit": "lot", "min_move": 0.01, "supported_timeframes": list(TIMEFRAMES), "fetched_at": utc_now()})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


def public_config() -> dict[str, Any]:
    hidden = {"mt5_password", "vantage_password"}
    public = {k: v for k, v in config.items() if k not in hidden}
    public["active_signal_timeframe"] = strategy_timeframe()
    public["daily_stop_loss_status"] = daily_stop_loss_status()
    public["has_vantage_password"] = bool(config.get("vantage_password"))
    return public


def startup_tasks() -> None:
    try:
        refresh_once(auto_trade=False)
    except Exception as exc:
        with state_lock:
            bot_state["last_error"] = str(exc)
    # start BTCUSD market-data workers after attempting historical M1 backfill
    try:
        history_status = ensure_historical_btcusd_candles(months=6)
        with state_lock:
            bot_state["btcusd_history_status"] = history_status
    except Exception as exc:
        with state_lock:
            bot_state["last_error"] = f"historical_candle_backfill_error: {exc}"
    try:
        start_tick_worker(symbol="BTCUSD", interval_seconds=1)
        start_candle_worker(symbol="BTCUSD", timeframe="M1", interval_seconds=60)
    except Exception:
        pass


def main() -> None:
    load_config()
    load_trades()
    signal_history_store.start_cleanup()
    threading.Timer(2.0, startup_tasks).start()
    app.run(host="127.0.0.1", port=5050, debug=False, use_reloader=False)


atexit.register(stop_tick_worker)
atexit.register(signal_history_store.stop_cleanup)
atexit.register(stop_candle_worker)
atexit.register(mt5_disconnect)


if __name__ == "__main__":
    main()

