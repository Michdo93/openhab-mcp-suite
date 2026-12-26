"""Small, explainable statistics. No model, no training, no extra packages."""

from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import datetime, timedelta

Points = list[tuple[datetime, float]]


def days_until(points: Points, target: float) -> float | None:
    """Days until a falling line through the points reaches the target, or None without a clear trend.

    Only the values since the last jump upwards count: that was a new battery.
    """
    start = 0
    for i in range(1, len(points)):
        if points[i][1] - points[i - 1][1] > 15:
            start = i
    points = points[start:]
    if len(points) < 3:
        return None
    first = points[0][0]
    days = [(t - first).total_seconds() / 86400 for t, _ in points]
    values = [v for _, v in points]
    if days[-1] < 1:
        return None
    slope, intercept = statistics.linear_regression(days, values)
    if slope >= -0.005:
        return None
    return max(0.0, (target - intercept) / slope - days[-1])


def hourly_profile(points: Points, hours: list[datetime]) -> list[tuple[datetime, float, float, float, int]]:
    """(hour, mean, low, high, number of days) for each future hour, from the same hour on similar days."""
    if not points:
        return []
    # Persistence stores changes: the last value stays valid until the next one
    by_hour: dict[tuple[bool, int], list[float]] = defaultdict(list)
    index, current = 0, None
    hour = points[0][0].replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    seen_days = set()
    while hour <= points[-1][0]:
        inside = []
        while index < len(points) and points[index][0] < hour:
            current = points[index][1]
            inside.append(current)
            index += 1
        value = statistics.fmean(inside) if inside else current
        slot = hour - timedelta(hours=1)
        by_hour[(slot.weekday() >= 5, slot.hour)].append(value)
        seen_days.add(slot.date())
        hour += timedelta(hours=1)
    if len(seen_days) < 3:
        return []
    result = []
    for moment in hours:
        values = by_hour.get((moment.weekday() >= 5, moment.hour)) or by_hour.get((moment.weekday() < 5, moment.hour))
        if values:
            values = sorted(values)
            low, high = values[len(values) // 10], values[-1 - len(values) // 10]
            result.append((moment, statistics.fmean(values), low, high, len(values)))
    return result


def cheapest_block(prices: Points, duration: timedelta) -> tuple[datetime, float, float] | None:
    """(start, average price, average price when starting at the first point) of the cheapest block."""
    if len(prices) < 2:
        return None
    step = min(b[0] - a[0] for a, b in zip(prices, prices[1:], strict=False))
    end = prices[-1][0] + step

    def average(start: datetime) -> float:
        total = 0.0
        for i, (time, price) in enumerate(prices):
            until = prices[i + 1][0] if i + 1 < len(prices) else end
            overlap = min(until, start + duration) - max(time, start)
            total += price * max(overlap, timedelta()).total_seconds()
        return total / duration.total_seconds()

    starts = [t for t, _ in prices if t + duration <= end]
    if not starts:
        return None
    best = min(starts, key=average)
    return best, average(best), average(starts[0])
