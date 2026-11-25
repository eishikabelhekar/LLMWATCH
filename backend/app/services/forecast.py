"""Monthly cost forecasting: month-to-date actuals + linear trend on recent daily spend."""
from __future__ import annotations

import calendar
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
from sklearn.linear_model import LinearRegression
from sqlalchemy.orm import Session


def monthly_forecast(db: Session, f, as_of: datetime | None = None, frame=None) -> dict:
    from .analytics import Filters, load_frame

    as_of = as_of or min(f.end, datetime.now(timezone.utc))
    month_start = as_of.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    days_in_month = calendar.monthrange(as_of.year, as_of.month)[1]
    month_end = month_start + timedelta(days=days_in_month)
    lookback_start = min(month_start, as_of - timedelta(days=28))

    if frame is not None and f.start <= lookback_start and f.end >= as_of and not f.status:
        hist = frame[(frame["timestamp"] >= lookback_start) & (frame["timestamp"] < as_of)] if not frame.empty else frame
    else:
        hist = load_frame(db, Filters(f.workspace_id, lookback_start, as_of, f.project_ids, f.providers, f.models, f.applications))
    if hist.empty:
        return {"month": month_start.strftime("%Y-%m"), "month_to_date": 0.0, "projected_total": None, "low": None, "high": None,
                "method": "insufficient_data", "confidence": "low", "daily_points": 0, "as_of": as_of.isoformat()}

    daily = hist[hist["cost"].notna()].set_index("timestamp")["cost"].resample("D").sum()
    full_days = daily[daily.index < pd.Timestamp(as_of).floor("D")]  # exclude partial current day from the fit
    mtd = float(hist.loc[(hist["timestamp"] >= month_start) & hist["cost"].notna(), "cost"].sum())

    elapsed = (as_of - month_start).total_seconds() / 86400
    remaining = max(0.0, days_in_month - elapsed)
    if len(full_days) >= 7:
        x = np.arange(len(full_days)).reshape(-1, 1)
        y = full_days.to_numpy()
        reg = LinearRegression().fit(x, y)
        fut_x = np.arange(len(full_days), len(full_days) + int(np.ceil(remaining))).reshape(-1, 1)
        pred = np.clip(reg.predict(fut_x), 0, None)
        # scale the last (partial) day
        if len(pred):
            frac = remaining - np.floor(remaining)
            if frac > 0:
                pred[-1] *= frac
        resid = y - reg.predict(x)
        sigma = float(np.std(resid, ddof=1)) if len(y) > 2 else 0.0
        projected = mtd + float(pred.sum())
        spread = 1.96 * sigma * np.sqrt(max(remaining, 1))
        method = "linear_regression_daily"
        confidence = "medium" if len(full_days) >= 14 else "low"
        slope = float(reg.coef_[0])
    else:
        rate = float(full_days.mean()) if len(full_days) else mtd / max(elapsed, 1 / 24)
        projected = mtd + rate * remaining
        spread = projected * 0.3
        method = "run_rate"
        confidence = "low"
        slope = None
    return {
        "month": month_start.strftime("%Y-%m"),
        "as_of": as_of.isoformat(),
        "month_to_date": round(mtd, 6),
        "projected_total": round(projected, 4),
        "low": round(max(mtd, projected - spread), 4),
        "high": round(projected + spread, 4),
        "daily_trend_slope": None if slope is None else round(slope, 6),
        "days_remaining": round(remaining, 2),
        "method": method,
        "confidence": confidence,
        "daily_points": int(len(full_days)),
        "month_end": month_end.isoformat(),
    }
