"""Budget alert webhooks.

When a project's estimated spend crosses 80% and then 100% of its
budget, RouteWise POSTs a small JSON payload to the project's webhook
URL if one is configured. Delivery is best-effort: a slow or failing
webhook must never delay or break the chat response that triggered it,
so every error is swallowed and reported in the result instead. Each
attempt is also written to the webhook delivery log by the caller.
"""
import httpx

ALERT_THRESHOLDS = (80, 100)


def crossed_thresholds(before_pct, after_pct):
    """Thresholds newly crossed moving from before_pct to after_pct."""
    return [t for t in ALERT_THRESHOLDS if before_pct < t <= after_pct]


def send_budget_alert(webhook_url, payload):
    """POST one alert.

    Return (delivered, status_code, error): delivered is True only on
    a 2xx response, status_code is the receiver's HTTP status when one
    answered, and error describes the failure otherwise. Never raises.
    """
    try:
        response = httpx.post(webhook_url, json=payload, timeout=3.0)
    except Exception as exc:
        return False, None, f"{type(exc).__name__}: {exc}"
    if 200 <= response.status_code < 300:
        return True, response.status_code, None
    return False, response.status_code, (
        f"receiver answered HTTP {response.status_code}")
