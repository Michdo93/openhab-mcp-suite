"""Looking back and a little ahead: persistence, batteries, forecasts, cheap hours."""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta
from typing import Annotated

from fastmcp.exceptions import ToolError
from pydantic import Field

from ..forecast import cheapest_block, days_until, hourly_profile
from ..registry import Services, tool
from ..semantics import semantic
from .home import ItemName


def _number(text: str) -> float | None:
    try:
        return float(str(text).split()[0])
    except (ValueError, IndexError):
        return {"ON": 1.0, "OPEN": 1.0, "OFF": 0.0, "CLOSED": 0.0}.get(str(text))


def series(s: Services, name: str, start: datetime, end: datetime | None = None) -> list[tuple[datetime, float]]:
    """Persisted numbers of an item, oldest first. ON/OPEN count as 1."""
    s.item(name)
    data = s.hub.Persistence.getItemPersistenceData(
        name,
        startTime=start.astimezone().isoformat(timespec="seconds"),
        endTime=(end or datetime.now()).astimezone().isoformat(timespec="seconds"),
    )
    if not isinstance(data, dict) or "data" not in data:
        raise ToolError(f"No history for {name}: {(data or {}).get('error', 'item not persisted')}")
    points = [(datetime.fromtimestamp(p["time"] / 1000), _number(p["state"])) for p in data["data"]]
    return sorted((t, v) for t, v in points if v is not None)


@tool("history", mini=True)
def item_history(
    s: Services,
    name: ItemName,
    hours: Annotated[float, Field(gt=0, le=24 * 366)] = 24,
    steps: Annotated[int, Field(ge=1, le=48, description="Number of averages over the period")] = 12,
) -> str:
    """Statistics of the past: minimum, maximum, average, change, and averages over equal steps."""
    now = datetime.now()
    start = now - timedelta(hours=hours)
    points = series(s, name, start)
    if not points:
        return f"{name}: nothing recorded in the last {hours:g} hours."
    values = [v for _, v in points]
    low, high = min(points, key=lambda p: p[1]), max(points, key=lambda p: p[1])
    fmt = "%d.%m. %H:%M"
    rows = [
        f"{name}, last {hours:g} h, {len(points)} values",
        f"min {low[1]:g} ({low[0]:{fmt}}), max {high[1]:g} ({high[0]:{fmt}}), "
        f"average {statistics.fmean(values):.2f}, change {values[-1] - values[0]:+g}",
    ]
    width = (now - start) / steps
    for i in range(steps):
        left = start + i * width
        part = [v for t, v in points if left <= t < left + width]
        if part:
            rows.append(f"{left:{fmt}}  {statistics.fmean(part):.2f}")
    return "\n".join(rows)


@tool("history")
def predict_item(
    s: Services,
    name: ItemName,
    hours: Annotated[int, Field(ge=1, le=48)] = 12,
    history_days: Annotated[int, Field(ge=3, le=90)] = 28,
) -> str:
    """What to expect in the next hours, from the usual course on the same kind of day (workday/weekend).

    A statistical habit, not knowledge: for switches the value is how often it was on at that hour.
    """
    points = series(s, name, datetime.now() - timedelta(days=history_days))
    now = datetime.now().replace(minute=0, second=0, microsecond=0)
    forecast = hourly_profile(points, [now + timedelta(hours=h) for h in range(1, hours + 1)])
    if not forecast:
        return f"Too little history for {name}: at least three days are needed."
    rows = [f"{name}, usual course from {history_days} days"]
    rows += [
        f"{t:%a %H:00}  {mean:.2f} (usually {low:.2f} to {high:.2f}, {n} days)" for t, mean, low, high, n in forecast
    ]
    return "\n".join(rows)


@tool("history")
def battery_report(s: Services, history_days: Annotated[int, Field(ge=2, le=366)] = 60) -> str:
    """All batteries, weakest first, with an estimate of when each one will be empty."""
    rows = []
    for item in s.home().items.values():
        tags = semantic(item) + " ".join(item.get("tags") or [])
        if item["type"] == "Group" or not (
            "LowBattery" in tags or "Battery" in tags or "batter" in item["name"].lower()
        ):
            continue
        state = str(item.get("state"))
        if item["type"] in ("Switch", "Contact"):
            if state in ("ON", "OPEN"):
                rows.append((0.0, f"{item['name']}: reports LOW, change it now"))
            continue
        level = _number(state)
        if level is None:
            rows.append((101.0, f"{item['name']}: no value"))
            continue
        try:
            points = series(s, item["name"], datetime.now() - timedelta(days=history_days))
        except ToolError:
            points = []
        left = days_until(points, 10)
        text = f"about {left:.0f} days until 10 %" if left is not None else "no trend yet"
        if level <= 10:
            text = "change it now"
        rows.append((level, f"{item['name']}: {level:g} %, {text}"))
    if not rows:
        return "No battery items found (tag LowBattery/Battery or 'battery' in the name)."
    return "\n".join(text for _, text in sorted(rows))


@tool("history")
def cheapest_hours(
    s: Services,
    price_item: Annotated[str, Field(description="Item whose persistence holds future prices")],
    duration_hours: Annotated[float, Field(gt=0, le=24)],
    within_hours: Annotated[int, Field(ge=1, le=72)] = 24,
) -> str:
    """The cheapest block of time ahead, e.g. for charging a car. Needs a price forecast in persistence."""
    now = datetime.now()
    prices = series(s, price_item, now, now + timedelta(hours=within_hours))
    best = cheapest_block(prices, timedelta(hours=duration_hours))
    if best is None:
        return f"{price_item} has no prices for the next {within_hours} hours that cover {duration_hours:g} hours."
    start, average, usual = best
    end = start + timedelta(hours=duration_hours)
    return (f"{start:%a %H:%M} to {end:%a %H:%M}, average {average:.4g} "
            f"(starting now or at the first price: {usual:.4g})")  # fmt: skip
