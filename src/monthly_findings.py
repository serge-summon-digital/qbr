"""Rule-based finding titles for the monthly Summon v2 deck.

Design guide rule 2: titles state the finding (what happened, with the number and
the comparison), so someone reading only the titles can follow the deck. These are
deterministic so they always agree with the numbers; account managers can reword
them in Slides.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import pandas as pd

LEVEL_THRESHOLD = 0.05  # changes smaller than +/-5% read as "held level" / "flat"


def _num(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _pct(change: float) -> str:
    return f"{abs(change) * 100:.0f}%"


def _int(value: float) -> str:
    return f"{int(round(value)):,}"


def money_short(value: float) -> str:
    if abs(value) >= 1_000_000:
        return f"£{value / 1_000_000:.1f}m"
    if abs(value) >= 1_000:
        return f"£{value / 1_000:.0f}k"
    return f"£{value:,.0f}"


def change_clause(change: float) -> str:
    """'rose 24%', 'fell 25%', 'held level (-3%)', 'doubled', 'tripled'."""
    if abs(change) < LEVEL_THRESHOLD:
        sign = "+" if change >= 0 else "-"
        return f"held level ({sign}{_pct(change)})"
    if 0.9 <= change < 1.1:
        return "doubled"
    if 1.9 <= change < 2.1:
        return "tripled"
    return f"rose {_pct(change)}" if change > 0 else f"fell {_pct(change)}"


def spend_phrase(change: float | None) -> str | None:
    if change is None:
        return None
    if abs(change) < LEVEL_THRESHOLD:
        sign = "+" if change >= 0 else "-"
        return f"flat spend ({sign}{_pct(change)})"
    return f"{_pct(change)} {'more' if change > 0 else 'less'} spend"


def summary_title(
    *,
    label: str,
    scope: dict[str, Any],
    month_name: str,
    is_overall: bool,
    lead_with_revenue: bool,
) -> str:
    total = scope.get("total") or {}
    prior = scope.get("prior_total") or {}
    yoy = scope.get("yoy") or {}
    subject = f"{month_name} leads" if is_overall else f"{label} leads"
    leads = _num(total.get("Sales Leads")) or 0.0
    leads_yoy = _num(yoy.get("Sales Leads"))

    if leads_yoy is None:
        prior_leads = _num(prior.get("Sales Leads")) or 0.0
        if leads > 0 and prior_leads == 0:
            return f"{subject} reached {_int(leads)}, against none in {month_name} last year"
        return f"{subject} came to {_int(leads)} in {month_name}"

    head = f"{subject} {change_clause(leads_yoy)} year on year to {_int(leads)}"
    spend = spend_phrase(_num(yoy.get("Cost")))
    revenue = _num(total.get("Revenue"))
    revenue_yoy = _num(yoy.get("Revenue"))

    if lead_with_revenue and revenue and revenue_yoy is not None:
        title = f"{head} and revenue {change_clause(revenue_yoy)} to {money_short(revenue)}"
        return f"{title}, on {spend}" if spend else title

    cpl = _num(total.get("CPL"))
    cpl_yoy = _num(yoy.get("CPL"))
    if spend and cpl is not None and cpl_yoy is not None and abs(cpl_yoy) >= LEVEL_THRESHOLD:
        verb = "lifting" if cpl_yoy > 0 else "cutting"
        return f"{head} on {spend}, {verb} CPL {_pct(cpl_yoy)} to £{cpl:,.0f}"
    if spend:
        return f"{head} on {spend}"
    return head


def _month_values(table: pd.DataFrame | None, column: str) -> list[tuple[str, float]]:
    if table is None or table.empty or column not in table.columns:
        return []
    rows = table[table["Month"] != "Total"]
    return [(str(row["Month"]), _num(row[column]) or 0.0) for _, row in rows.iterrows()]


def yoy_chart_title(
    *,
    label: str,
    metric: str,
    monthly: pd.DataFrame,
    prior_monthly: pd.DataFrame | None,
    year: int,
    is_overall: bool,
) -> str:
    """Title for the leads / revenue YoY bar chart slide. metric: 'leads' or 'revenue'."""
    column = "Sales Leads" if metric == "leads" else "Revenue"
    plural = metric == "leads"
    subject = metric.capitalize() if is_overall else f"{label} {metric}"
    current = _month_values(monthly, column)
    prior = dict(_month_values(prior_monthly, column))
    current_total = sum(value for _, value in current)
    prior_total = sum(prior.get(month, 0.0) for month, _ in current)
    fmt = _int if plural else money_short

    if prior_total == 0:
        if current_total == 0:
            return f"No {label + ' ' if not is_overall else ''}{metric} recorded this year or last".strip()
        return f"{subject} reached {fmt(current_total)} year to date, against none last year"
    if current_total == 0:
        owner = label if not is_overall else "The account"
        return f"{owner} has recorded no {metric} this year, against {fmt(prior_total)} last year"

    change = current_total / prior_total - 1
    if abs(change) < LEVEL_THRESHOLD:
        ytd = "level with last year to date"
    else:
        ytd = f"{'up' if change > 0 else 'down'} {_pct(change)} year to date"

    ahead = sum(1 for month, value in current if value > prior.get(month, 0.0))
    months = len(current)
    have = "have" if plural else "has"
    if ahead == months:
        return f"{subject} {have} beaten last year every month, {ytd}"
    if ahead == 0:
        return f"{subject} {have} trailed last year in every month of {year}, {ytd}"
    latest_month, latest_value = current[-1]
    latest_ahead = latest_value > prior.get(latest_month, 0.0)
    latest = _full_month(latest_month)
    behind = months - ahead
    if ahead > behind:
        tail = "including" if latest_ahead else "but not"
        return f"{subject} {have} beaten last year in {ahead} of {months} months, {tail} {latest}, {ytd}"
    tail = "including" if not latest_ahead else "but not"
    return f"{subject} {have} trailed last year in {behind} of {months} months, {tail} {latest}, {ytd}"


def _full_month(abbrev: str) -> str:
    try:
        return pd.to_datetime(abbrev, format="%b").strftime("%B")
    except ValueError:
        return abbrev


def headline(overall: dict[str, Any], month_name: str, year: int) -> tuple[str, str]:
    """(big number, supporting sentence) for slide 2."""
    total = overall.get("total") or {}
    yoy = overall.get("yoy") or {}
    leads = _num(total.get("Sales Leads")) or 0.0
    leads_yoy = _num(yoy.get("Sales Leads"))
    monthly = overall.get("monthly")
    prior_monthly = overall.get("prior_monthly")
    ytd_text = ""
    current_ytd = sum(v for _, v in _month_values(monthly, "Sales Leads"))
    prior_ytd = sum(v for _, v in _month_values(prior_monthly, "Sales Leads"))
    if prior_ytd > 0:
        ytd_change = current_ytd / prior_ytd - 1
        if abs(ytd_change) < LEVEL_THRESHOLD:
            ytd_text = ", and level with last year to date"
        else:
            ytd_text = f", and {'up' if ytd_change > 0 else 'down'} {_pct(ytd_change)} year to date"
    if leads_yoy is None:
        return _int(leads), f"Sales leads in {month_name} {year}{ytd_text}"
    return (
        f"{leads_yoy * 100:+.1f}%",
        f"Sales leads ({_int(leads)}) compared with {month_name} {year - 1}{ytd_text}",
    )


MIX_ROWS: Sequence[tuple[str, str]] = (
    ("GENERIC", "Generic"),
    ("PMAX", "Performance Max"),
    ("DG", "Demand Gen"),
)


def mix_cell(current: float, prior: float) -> str:
    if prior == 0:
        return "New" if current > 0 else "-"
    return f"{(current / prior - 1) * 100:+.0f}%"


def campaign_mix_values(scope: dict[str, Any]) -> dict[str, str]:
    """Token suffix -> value for the 'Leads by campaign type, YoY' panel."""
    data = scope.get("campaign_leads_month") or {"current": {}, "prior": {}}
    current, prior = data.get("current", {}), data.get("prior", {})
    values = {
        key: mix_cell(current.get(name, 0.0), prior.get(name, 0.0)) for key, name in MIX_ROWS
    }
    total = scope.get("total") or {}
    prior_total = scope.get("prior_total") or {}
    values["TOTAL"] = mix_cell(
        _num(total.get("Sales Leads")) or 0.0, _num(prior_total.get("Sales Leads")) or 0.0
    )
    return values


__all__ = [
    "campaign_mix_values",
    "change_clause",
    "headline",
    "mix_cell",
    "money_short",
    "summary_title",
    "yoy_chart_title",
]
