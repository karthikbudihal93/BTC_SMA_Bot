"""
zero_lag_trend_signals.py

Faithful Python implementation of the TradingView indicator:
"Zero Lag Trend Signals (MTF) [AlgoAlpha]"

The trading logic is intentionally kept identical:

Trend turns Bullish:
    close crosses above (zlema + volatility)

Trend turns Bearish:
    close crosses below (zlema - volatility)

Bullish Entry:
    close crosses above zlema
    AND trend == 1
    AND previous trend == 1

Bearish Entry:
    close crosses below zlema
    AND trend == -1
    AND previous trend == -1
"""

from __future__ import annotations

import numpy as np
import pandas as pd


class ZeroLagTrendSignals:

    def __init__(self, length: int = 70, multiplier: float = 1.2):
        self.length = length
        self.multiplier = multiplier

    @staticmethod
    def _ema(series: pd.Series, length: int) -> pd.Series:
        return series.ewm(span=length, adjust=False).mean()

    def _atr(self, df: pd.DataFrame) -> pd.Series:
        high = df["high"]
        low = df["low"]
        close = df["close"]

        prev_close = close.shift(1)

        tr = pd.concat(
            [
                high - low,
                (high - prev_close).abs(),
                (low - prev_close).abs(),
            ],
            axis=1,
        ).max(axis=1)

        # Pine ta.atr() uses Wilder's RMA
        return tr.ewm(alpha=1 / self.length, adjust=False).mean()

    def calculate(self, df: pd.DataFrame) -> pd.DataFrame:

        df = df.copy()

        lag = (self.length - 1) // 2

        source = df["close"] + (df["close"] - df["close"].shift(lag))

        df["zlema"] = self._ema(source, self.length)

        atr = self._atr(df)

        df["volatility"] = (
            atr.rolling(self.length * 3, min_periods=1).max()
            * self.multiplier
        )

        df["upper_band"] = df["zlema"] + df["volatility"]
        df["lower_band"] = df["zlema"] - df["volatility"]

        trend = []
        current_trend = 0

        for i in range(len(df)):

            if i == 0:
                trend.append(current_trend)
                continue

            prev_close = df["close"].iat[i - 1]
            close = df["close"].iat[i]

            prev_upper = df["upper_band"].iat[i - 1]
            upper = df["upper_band"].iat[i]

            prev_lower = df["lower_band"].iat[i - 1]
            lower = df["lower_band"].iat[i]

            bullish_cross = (
                pd.notna(prev_upper)
                and pd.notna(upper)
                and prev_close <= prev_upper
                and close > upper
            )

            bearish_cross = (
                pd.notna(prev_lower)
                and pd.notna(lower)
                and prev_close >= prev_lower
                and close < lower
            )

            if bullish_cross:
                current_trend = 1

            if bearish_cross:
                current_trend = -1

            trend.append(current_trend)

        df["trend"] = trend

        prev_close = df["close"].shift(1)
        prev_zlema = df["zlema"].shift(1)

        cross_above = (
            (prev_close <= prev_zlema)
            & (df["close"] > df["zlema"])
        )

        cross_below = (
            (prev_close >= prev_zlema)
            & (df["close"] < df["zlema"])
        )

        df["bullish_trend"] = (
            (df["trend"] == 1)
            & (df["trend"].shift(1) <= 0)
        )

        df["bearish_trend"] = (
            (df["trend"] == -1)
            & (df["trend"].shift(1) >= 0)
        )

        df["buy_signal"] = (
            cross_above
            & (df["trend"] == 1)
            & (df["trend"].shift(1) == 1)
        )

        df["sell_signal"] = (
            cross_below
            & (df["trend"] == -1)
            & (df["trend"].shift(1) == -1)
        )

        return df


if __name__ == "__main__":

    import argparse

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--csv",
        required=True,
        help="CSV containing open,high,low,close columns",
    )

    parser.add_argument(
        "--output",
        default="signals.csv",
    )

    args = parser.parse_args()

    data = pd.read_csv(args.csv)

    indicator = ZeroLagTrendSignals()

    result = indicator.calculate(data)

    result.to_csv(args.output, index=False)

    print(result.tail(20)[[
        "close",
        "zlema",
        "upper_band",
        "lower_band",
        "trend",
        "bullish_trend",
        "bearish_trend",
        "buy_signal",
        "sell_signal",
    ]])
