"""One thread-safe call allowance shared by all model work in an operation."""
from __future__ import annotations

from threading import Lock
from decimal import Decimal
from math import isfinite

DEFAULT_MAX_CALLS = 20


def result_usage(event: dict) -> dict:
    """Return provider-reported values without replacing unavailable fields with zero."""
    usage = event.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    return {key: value for key, value in {
        "cost_usd": event.get("total_cost_usd"),
        "duration_ms": event.get("duration_ms"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "cache_creation_input_tokens": usage.get("cache_creation_input_tokens"),
        "cache_read_input_tokens": usage.get("cache_read_input_tokens"),
    }.items() if (type(value) is int and 0 <= value < 2**63)
        or (isinstance(value, float) and isfinite(value) and value >= 0)}


class CallBudget:
    def __init__(self, limit=DEFAULT_MAX_CALLS, *, max_cost_usd: float | None = None):
        """Create an unused allowance; reject limits that are not positive integers."""
        if type(limit) is not int or limit < 1:
            raise ValueError('max-calls must be a positive integer')
        if max_cost_usd is not None and (type(max_cost_usd) not in (int, float)
                or not isfinite(max_cost_usd) or max_cost_usd <= 0):
            raise ValueError('max-cost-usd must be a positive finite number')
        self.limit = limit
        self.max_cost_usd = max_cost_usd
        self.used = 0
        self._lock = Lock()
        self._attempts: dict[int, dict] = {}

    def require(self, count):
        """Raise ValueError if count exceeds the remaining allowance, without reserving it."""
        with self._lock:
            if count > self.limit - self.used:
                raise ValueError(f'Operation needs up to {count} calls; only {self.limit-self.used} remain. Explicitly raise --max-calls to authorize more.')

    def consume(self, stage: str | None = None) -> int:
        """Atomically charge one attempt, raising ValueError if the allowance is exhausted."""
        with self._lock:
            if self.used >= self.limit:
                raise ValueError('Model call budget exhausted')
            if self.max_cost_usd is not None:
                self._remaining_cost()
            self.used += 1  # A failed launch/response still consumes an attempt.
            if stage or self.max_cost_usd is not None:
                self._attempts[self.used] = {"stage": stage, "reported_usage": None}
            return self.used

    def record_usage(self, attempt: int, usage: dict | None) -> None:
        with self._lock:
            self._attempts[attempt]["reported_usage"] = usage or None
            if self.max_cost_usd is not None:
                self._remaining_cost(allow_exhausted=True)

    def _remaining_cost(self, *, allow_exhausted: bool = False) -> Decimal:
        """Fail closed on unreported cost; caller holds the budget lock."""
        if self.max_cost_usd is None:
            raise ValueError('A dollar ceiling is required')
        spent = Decimal(0)
        for row in self._attempts.values():
            usage = row['reported_usage']
            cost = usage.get('cost_usd') if isinstance(usage, dict) else None
            if not isinstance(cost, (int, float)) or isinstance(cost, bool) or not isfinite(cost) or cost < 0:
                raise ValueError('Provider cost is unavailable; capped execution cannot continue')
            spent += Decimal(str(cost))
        remaining = Decimal(str(self.max_cost_usd)) - spent
        if remaining < 0 or (remaining == 0 and not allow_exhausted):
            raise ValueError('Model dollar budget exhausted')
        return remaining

    def remaining_cost_usd(self) -> float | None:
        """Return a best-effort CLI budget, refusing outstanding unknown charges."""
        with self._lock:
            return None if self.max_cost_usd is None else float(self._remaining_cost())

    def usage_report(self) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self._attempts.values()]

    def report(self):
        """Return a consistent snapshot of the limit, used calls, and remaining calls."""
        with self._lock:
            result: dict = {'limit': self.limit, 'used': self.used, 'remaining': self.limit-self.used}
            if self.max_cost_usd is not None:
                costs = [(row.get('reported_usage') or {}).get('cost_usd') for row in self._attempts.values()]
                known = [cost for cost in costs if isinstance(cost, (int, float))
                         and not isinstance(cost, bool) and isfinite(cost) and cost >= 0]
                result.update(max_cost_usd=self.max_cost_usd, reported_cost_usd=float(sum(Decimal(str(cost)) for cost in known)),
                              unknown_cost_attempts=len(costs) - len(known))
            return result
