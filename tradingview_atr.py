"""
TradingView-style ATR calculator.

Defaults:
  python tradingview_atr.py

Configurable:
  python tradingview_atr.py --symbol BTCUSDT --timeframe 3m --length 10
"""
from __future__ import annotations

import argparse
import json
import math
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"
DEFAULT_SYMBOL = "BTCUSDT"
DEFAULT_TIMEFRAME = "3m"
DEFAULT_LENGTH = 10
DEFAULT_CANDLE_LIMIT = 300


@dataclass(frozen=True)
class Candle:
    timestamp_ms: int
    open: float
    high: float
    low: float
    close: float


def fetch_binance_ohlc(symbol: str, timeframe: str, limit: int = DEFAULT_CANDLE_LIMIT) -> list[Candle]:
    query = urllib.parse.urlencode(
        {
            "symbol": symbol.upper(),
            "interval": timeframe,
            "limit": max(2, min(1000, int(limit))),
        }
    )
    request = urllib.request.Request(
        f"{BINANCE_KLINES_URL}?{query}",
        headers={"User-Agent": "mt5-bot-tradingview-atr/1.0"},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))

    candles: list[Candle] = []
    for row in payload:
        candles.append(
            Candle(
                timestamp_ms=int(row[0]),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
            )
        )
    return candles


def true_ranges(candles: list[Candle]) -> list[float]:
    ranges: list[float] = []
    previous_close: float | None = None
    for candle in candles:
        high_low = candle.high - candle.low
        if previous_close is None:
            current_tr = high_low
        else:
            current_tr = max(
                high_low,
                abs(candle.high - previous_close),
                abs(candle.low - previous_close),
            )
        ranges.append(current_tr)
        previous_close = candle.close
    return ranges


def rma(values: list[float], length: int) -> list[float | None]:
    if length <= 0:
        raise ValueError("ATR length must be greater than zero")
    if len(values) < length:
        raise ValueError(f"Need at least {length} true range values, got {len(values)}")

    result: list[float | None] = [None] * len(values)
    previous_atr = sum(values[:length]) / length
    result[length - 1] = previous_atr

    for index in range(length, len(values)):
        previous_atr = ((previous_atr * (length - 1)) + values[index]) / length
        result[index] = previous_atr
    return result


def calculate_atr(candles: list[Candle], length: int = DEFAULT_LENGTH) -> dict[str, Any]:
    trs = true_ranges(candles)
    atrs = rma(trs, length)
    current_atr = atrs[-1]
    previous_atr = next((value for value in reversed(atrs[:-1]) if value is not None), None)
    if current_atr is None:
        raise ValueError("ATR unavailable; fetch more candles")

    last = candles[-1]
    previous_tr = trs[-2] if len(trs) >= 2 else None
    timestamp = datetime.fromtimestamp(last.timestamp_ms / 1000, tz=timezone.utc).isoformat()
    return {
        "current_atr": current_atr,
        "previous_atr": previous_atr,
        "current_tr": trs[-1],
        "previous_tr": previous_tr,
        "last_candle": {
            "open": last.open,
            "high": last.high,
            "low": last.low,
            "close": last.close,
        },
        "timestamp": timestamp,
    }


def latest_atr(
    symbol: str = DEFAULT_SYMBOL,
    timeframe: str = DEFAULT_TIMEFRAME,
    length: int = DEFAULT_LENGTH,
    limit: int = DEFAULT_CANDLE_LIMIT,
) -> dict[str, Any]:
    candles = fetch_binance_ohlc(symbol=symbol, timeframe=timeframe, limit=max(limit, length + 2))
    result = calculate_atr(candles, length=length)
    result.update({"symbol": symbol.upper(), "timeframe": timeframe, "length": length})
    return result


def fmt(value: Any) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "--"
    if not math.isfinite(number):
        return "--"
    return f"{number:.4f}"


def print_atr_report(result: dict[str, Any]) -> None:
    candle = result["last_candle"]
    print(f"Symbol: {result['symbol']}")
    print(f"Timeframe: {result['timeframe']}")
    print(f"ATR Length: {result['length']}")
    print(f"Timestamp: {result['timestamp']}")
    print(f"Current ATR: {fmt(result['current_atr'])}")
    print(f"Previous ATR: {fmt(result['previous_atr'])}")
    print(f"Current TR: {fmt(result['current_tr'])}")
    print(f"Previous TR: {fmt(result['previous_tr'])}")
    print(
        "Last candle OHLC: "
        f"O={fmt(candle['open'])} H={fmt(candle['high'])} "
        f"L={fmt(candle['low'])} C={fmt(candle['close'])}"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Calculate ATR like TradingView ta.atr() using Wilder RMA.")
    parser.add_argument("--symbol", default=DEFAULT_SYMBOL, help="Exchange symbol, default BTCUSDT")
    parser.add_argument("--timeframe", default=DEFAULT_TIMEFRAME, help="Binance interval, default 3m")
    parser.add_argument("--length", type=int, default=DEFAULT_LENGTH, help="ATR length, default 10")
    parser.add_argument("--limit", type=int, default=DEFAULT_CANDLE_LIMIT, help="Candles to fetch, default 300")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    result = latest_atr(args.symbol, args.timeframe, args.length, args.limit)
    print_atr_report(result)


if __name__ == "__main__":
    main()
