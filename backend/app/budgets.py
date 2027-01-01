"""Budget periods: lifetime (the default) or monthly.

A monthly project's budget applies to the current UTC calendar month.
Spend checks and budget alerts count only request-log rows from the
first of the month, so last month's spend stops blocking requests when
the month rolls over. Alert flags remember which month they belong to
(``budget_alert_period``, "YYYY-MM") and are cleared the first time a
new month is seen, so each month can alert again. The reset is lazy:
it happens on the next chat request or alert check, not on a timer.
"""
from datetime import datetime, timezone

BUDGET_PERIODS = ("none", "monthly")


def utcnow():
    return datetime.now(timezone.utc)


def period_key(now=None):
    """The "YYYY-MM" key for the UTC month containing ``now``."""
    now = now or utcnow()
    return f"{now.year:04d}-{now.month:02d}"


def period_start(now=None):
    """Midnight UTC on the first of the month containing ``now``."""
    now = now or utcnow()
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc)


def is_monthly(project):
    return getattr(project, "budget_period", "none") == "monthly"


def ensure_alert_period(db, project, now=None):
    """Re-arm budget alerts when a monthly project enters a new month.

    Returns True when flags were reset. Lifetime projects never reset.
    """
    if not is_monthly(project):
        return False
    key = period_key(now)
    if project.budget_alert_period == key:
        return False
    project.budget_alert_period = key
    project.budget_alert_80_sent = False
    project.budget_alert_100_sent = False
    db.commit()
    return True
