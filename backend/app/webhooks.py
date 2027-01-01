"""Budget alert webhooks.

When a project's estimated spend crosses 80% and then 100% of its
budget, RouteWise POSTs a small JSON payload to the project's webhook
URL if one is configured. Delivery is best-effort: a slow or failing
webhook must never delay or break the chat response that triggered it,
so every error is swallowed and reported as False.
"""
import httpx

ALERT_THRESHOLDS = (80, 100)


def crossed_thresholds(before_pct, after_pct):
    """Thresholds newly crossed moving from before_pct to after_pct."""
    return [t for t in ALERT_THRESHOLDS if before_pct < t <= after_pct]


def send_budget_alert(webhook_url, payload):
    """POST one alert. Return True on a 2xx response, False otherwise."""
    try:
        response = httpx.post(webhook_url, json=payload, timeout=3.0)
        return 200 <= response.status_code < 300
    except Exception:
        return False
