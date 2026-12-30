"""Whole-day bootstrap confidence intervals for closed trades. Python 3.10+, stdlib only."""
from __future__ import annotations

import math
import random
from collections import defaultdict
from datetime import timezone
from zoneinfo import ZoneInfo

MIN_RESAMPLES = 1000
FEW_DAYS = 30  # Rule of thumb for the warning below, not a guarantee above it.

def day_zone(name):
    if name.upper() == "UTC":
        return timezone.utc  # Works even where no time zone database is installed.
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError) as exc:
        raise ValueError(f"unknown time zone: {name}") from exc

def local_date(trade, key, zone):
    """Date of trade[key] in zone. Without an offset, Python would assume the host's zone."""
    value = trade[key]
    if value.utcoffset() is None:
        raise ValueError(f"trade {key} must have an explicit UTC offset")
    return value.astimezone(zone).date()

def quantile(ordered, q):
    """Linear interpolation between the closest ranks of an ascending list."""
    position = q * (len(ordered) - 1)
    low = math.floor(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)

def day_bootstrap(trades, resamples=10000, confidence=0.95, seed=0, day_timezone="UTC"):
    """Percentile intervals for mean net P&L, resampling whole days with replacement.

    Each trade needs timezone-aware "entry" and "exit" datetimes and a "net" number.
    A datetime without a UTC offset raises ValueError.
    A trade belongs to the calendar date of its exit in day_timezone, because that is
    when its P&L is realized. All trades of a drawn day are kept together, so that
    trades which share one day's market are not treated as independent evidence.
    """
    if resamples < MIN_RESAMPLES:
        raise ValueError(f"bootstrap resamples must be at least {MIN_RESAMPLES}")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be between 0 and 1")
    zone = day_zone(day_timezone)
    by_day, multi_day = defaultdict(list), 0
    for t in trades:
        day = local_date(t, "exit", zone)
        multi_day += local_date(t, "entry", zone) != day
        by_day[day].append(t["net"])
    # Sorted days and fsum make the result independent of the row order in the file.
    days = [(math.fsum(by_day[d]), len(by_day[d])) for d in sorted(by_day)]
    n = len(days)
    result = {
        "method": "percentile bootstrap of whole days",
        "day_assignment": "calendar date of exit", "day_timezone": day_timezone,
        "resamples": resamples, "confidence": confidence, "seed": seed,
        "days_with_trades": n, "trades": sum(c for _, c in days),
        "largest_day_trades": max((c for _, c in days), default=0),
        "multi_day_trades": multi_day,
        "mean_net_per_trade": None, "mean_net_per_trade_interval": None,
        "mean_net_per_day": None, "mean_net_per_day_interval": None,
        "warnings": [],
    }
    if n:
        total = math.fsum(p for p, _ in days)
        result["mean_net_per_trade"] = total / result["trades"]
        result["mean_net_per_day"] = total / n
    if n < 2:
        result["warnings"].append("At least two days with trades are needed for an interval.")
        return result
    if n < FEW_DAYS:
        result["warnings"].append(
            f"Only {n} days with trades; the interval is probably too narrow.")
    if multi_day:
        result["warnings"].append(
            f"{multi_day} trades were held past their entry day; whole-day resampling "
            "does not capture dependence between days.")
    rng = random.Random(seed)
    per_trade, per_day = [], []
    for _ in range(resamples):
        # Python keeps random() repeatable for a seed across versions, unlike choices().
        drawn = [days[int(rng.random() * n)] for _ in range(n)]
        net = math.fsum(p for p, _ in drawn)
        per_trade.append(net / sum(c for _, c in drawn))
        per_day.append(net / n)
    tail = (1 - confidence) / 2
    for name, values in (("mean_net_per_trade", per_trade), ("mean_net_per_day", per_day)):
        values.sort()
        result[name+"_interval"] = [quantile(values, tail), quantile(values, 1-tail)]
    return result
