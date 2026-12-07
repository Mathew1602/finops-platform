"""Bonus A + B: cost forecasting and cost anomaly detection.

Floci does not support Cost Explorer `get_cost_forecast` (UnknownOperationException,
see finops/capabilities.py), so forecasts are calculated here from the
synthetic billing records. Everything on this page is therefore SIMULATED.

Forecast methods (all fitted on daily spend):
  * Linear regression      : straight-line trend, cost = a + b x day
  * Compound growth        : straight line on log(cost), i.e. a constant % growth per day
  * 30-day moving average  : flat at the last 30 days' average (a naive baseline)
A monthly forecast is the sum of the predicted daily costs. The range is
+/- 1.96 x residual standard deviation x sqrt(days), assuming independent daily noise.
`backtest` hides the last complete month, forecasts it, and reports the error.

Anomaly detection: a day is flagged when its cost is both
  * at least `ratio` x its expected value (median of the previous 28 days), and
  * more than `z` standard deviations above it,
which catches the brief's example (average $100, today $250) without flagging
normal weekday/weekend swings.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from finops import billing as B

METHODS = ["Linear regression", "Compound growth", "30-day moving average"]


def daily_series(df: pd.DataFrame) -> pd.Series:
    """Total spend per calendar day."""
    return df.groupby("date").cost_usd.sum().asfreq("D", fill_value=0.0)


def _fit(series: pd.Series, method: str):
    """Return (predict(days_since_start) -> daily cost, residual std)."""
    x = np.arange(len(series), dtype=float)
    y = series.to_numpy()
    if method == "Linear regression":
        b, a = np.polyfit(x, y, 1)
        resid = y - (a + b * x)
        return (lambda t: a + b * t), resid.std(ddof=2)
    if method == "Compound growth":
        b, a = np.polyfit(x, np.log(np.maximum(y, 1e-6)), 1)
        resid = y - np.exp(a + b * x)
        return (lambda t: np.exp(a + b * t)), resid.std(ddof=2)
    if method == "30-day moving average":
        level = y[-30:].mean()
        resid = y[-30:] - level
        return (lambda t: np.full_like(np.asarray(t, dtype=float), level)), resid.std(ddof=1)
    raise ValueError(method)


def forecast(df: pd.DataFrame, months: int = 3, method: str = "Linear regression") -> tuple[pd.DataFrame, pd.DataFrame]:
    """(daily history + forecast, monthly forecast table) for the next `months` calendar months.

    The current partial month is completed with forecast days, so its row shows
    actual-to-date + forecast for the remaining days.
    """
    s = daily_series(df)
    predict, sd = _fit(s, method)
    last = s.index.max()
    horizon_end = (last + pd.offsets.MonthBegin(1) + pd.DateOffset(months=months)) - pd.Timedelta(days=1)
    future = pd.date_range(last + pd.Timedelta(days=1), horizon_end, freq="D")
    t = np.arange(len(s), len(s) + len(future), dtype=float)
    fdays = pd.DataFrame({"date": future, "cost_usd": np.maximum(predict(t), 0), "kind": "forecast"})
    hist = pd.DataFrame({"date": s.index, "cost_usd": s.to_numpy(), "kind": "actual"})
    hist["fitted"] = predict(np.arange(len(s), dtype=float))
    daily = pd.concat([hist, fdays], ignore_index=True)

    daily["month"] = daily.date.dt.to_period("M").dt.to_timestamp()
    rows = []
    for month, g in daily[daily.month >= fdays.date.min().to_period("M").to_timestamp()].groupby("month"):
        actual = g[g.kind == "actual"].cost_usd.sum()
        fc = g[g.kind == "forecast"].cost_usd.sum()
        n = int((g.kind == "forecast").sum())
        band = 1.96 * sd * np.sqrt(n)
        rows.append({"month": month, "actual_to_date_usd": actual, "forecast_days": n,
                     "forecast_usd": actual + fc, "low_usd": actual + max(fc - band, 0), "high_usd": actual + fc + band,
                     "method": method, "source": "simulated"})
    return daily, pd.DataFrame(rows)


def backtest(df: pd.DataFrame, method: str) -> dict | None:
    """Forecast the last complete month from the data before it; return the error."""
    months = B.full_months(df)
    if len(months) < 4:
        return None
    test = months[-1]
    train = df[df.date < test]
    _, fc = forecast(train, months=1, method=method)
    row = fc[fc.month == test]
    if row.empty:
        return None
    predicted = float(row.forecast_usd.iloc[0])
    actual = float(B.filter_period(df, *B.month_bounds(test)).cost_usd.sum())
    return {"method": method, "month": test, "actual_usd": actual, "forecast_usd": predicted,
            "error_pct": 100 * (predicted - actual) / actual if actual else np.nan}


def first_breach(monthly_fc: pd.DataFrame, budget: float) -> pd.Timestamp | None:
    over = monthly_fc[monthly_fc.forecast_usd > budget]
    return None if over.empty else over.month.iloc[0]


# ------------------------------------------------------------------ anomalies

def detect_anomalies(df: pd.DataFrame, by: list[str] | None = None, window: int = 28,
                     ratio: float = 1.5, z: float = 3.0, min_excess_usd: float = 5.0) -> pd.DataFrame:
    """Days whose cost is unusually high compared with the previous `window` days.

    by: grouping columns (e.g. ["service"] or ["department", "service"]); None = total spend.
    Expected value = rolling median of the previous days (the day itself is excluded).
    """
    by = by or []
    keys = by + ["date"]
    d = df.groupby(keys).cost_usd.sum().reset_index().sort_values(keys)
    if by:
        g = d.groupby(by).cost_usd
        d["expected_usd"] = g.transform(lambda s: s.shift(1).rolling(window, min_periods=14).median())
        d["std_usd"] = g.transform(lambda s: s.shift(1).rolling(window, min_periods=14).std())
    else:
        d["expected_usd"] = d.cost_usd.shift(1).rolling(window, min_periods=14).median()
        d["std_usd"] = d.cost_usd.shift(1).rolling(window, min_periods=14).std()
    d = d.dropna(subset=["expected_usd", "std_usd"])
    d["ratio"] = d.cost_usd / d.expected_usd
    d["z_score"] = (d.cost_usd - d.expected_usd) / d.std_usd.replace(0, np.nan)
    d["excess_usd"] = d.cost_usd - d.expected_usd
    flagged = d[(d.ratio >= ratio) & (d.z_score >= z) & (d.excess_usd >= min_excess_usd)]
    return flagged.sort_values("excess_usd", ascending=False).assign(source="simulated").reset_index(drop=True)
