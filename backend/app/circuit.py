"""Per-provider circuit breaker for the chat gateway.

After a run of consecutive failures from one provider, the gateway stops
calling it for a cooldown window and falls back to the next model
instead of paying the failure latency on every request. When the
cooldown ends, one trial request is let through (half-open): success
closes the circuit, failure opens it again for another cooldown.

State is in-memory and per gateway process, like the rate limiter. A
multi-instance deploy would move it to Redis, where the prompt cache
already lives.
"""
import threading
import time


class ProviderCircuitBreaker:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._state = {}
        self._lock = threading.Lock()

    def _entry(self, provider):
        return self._state.setdefault(
            provider, {"failures": 0, "open_until": 0.0, "trial": False})

    def allow(self, provider, threshold, cooldown_seconds, now=None):
        """Return (allowed, skip_reason). threshold <= 0 disables."""
        if threshold <= 0:
            return True, ""
        now = self._clock() if now is None else now
        with self._lock:
            entry = self._entry(provider)
            if entry["failures"] < threshold:
                return True, ""
            if now < entry["open_until"]:
                remaining = entry["open_until"] - now
                return False, (
                    f"{provider} circuit open after {entry['failures']} "
                    f"consecutive failures, cooling down for "
                    f"{remaining:.0f}s more")
            if entry["trial"]:
                return False, (
                    f"{provider} circuit half-open, trial request already "
                    f"in flight")
            # Cooldown over: let one trial request through.
            entry["trial"] = True
            return True, ""

    def record_success(self, provider):
        with self._lock:
            entry = self._entry(provider)
            entry["failures"] = 0
            entry["open_until"] = 0.0
            entry["trial"] = False

    def record_failure(self, provider, threshold, cooldown_seconds,
                       now=None):
        now = self._clock() if now is None else now
        with self._lock:
            entry = self._entry(provider)
            entry["failures"] += 1
            entry["trial"] = False
            if threshold > 0 and entry["failures"] >= threshold:
                entry["open_until"] = now + cooldown_seconds

    def snapshot(self, threshold, cooldown_seconds, now=None):
        """Provider circuit states for the readiness check. No secrets."""
        now = self._clock() if now is None else now
        states = {}
        with self._lock:
            for provider, entry in self._state.items():
                if threshold <= 0 or entry["failures"] < threshold:
                    state = "closed"
                elif now < entry["open_until"]:
                    state = "open"
                else:
                    state = "half_open"
                states[provider] = {
                    "state": state,
                    "consecutive_failures": entry["failures"],
                    "cooldown_remaining_seconds": round(
                        max(0.0, entry["open_until"] - now), 1),
                }
        return states

    def clear(self):
        with self._lock:
            self._state.clear()


breaker = ProviderCircuitBreaker()
