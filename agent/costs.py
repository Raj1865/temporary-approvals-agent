"""Date and cost calculations."""
import calendar
from datetime import date, timedelta


def charge_dates(first, last, charge_day):
    """Return all monthly billing dates in a period, inclusive."""
    dates = []
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        charged = date(year, month, min(charge_day, calendar.monthrange(year, month)[1]))     # handles short months
        if first <= charged <= last:
            dates.append(charged)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return dates


def spent_since(record, end, today):
    """Return the number of payments after the end date, and their total."""
    if not record.per_month:
        return 0, 0
    last = min(today, record.ends_on) if record.ends_on else today
    times = len(charge_dates(end + timedelta(days=1), last, record.charge_day))
    return times, times * record.per_month


def last_day(record, today, notice_days):
    """Return the earliest last day after the notice period, just before the next payment."""
    earliest = today + timedelta(days=notice_days)
    if not record.per_month:
        return earliest
    next_charge = charge_dates(earliest, earliest + timedelta(days=40), record.charge_day)[0]
    return next_charge - timedelta(days=1)


def how_long(start, end):
    """Format a period, e.g. "30 months", "6 weeks" or "3 days"."""
    days = (end - start).days
    if days >= 60:
        return f"{round(days / 30.44)} months"
    if days >= 14:
        return f"{round(days / 7)} weeks"
    return f"{days} day" + ("" if days == 1 else "s")
