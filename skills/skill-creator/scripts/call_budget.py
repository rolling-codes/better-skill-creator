"""One thread-safe call allowance shared by all model work in an operation."""
from __future__ import annotations

from threading import Lock
from math import isfinite
from collections.abc import Iterable
from decimal import Decimal, localcontext

DEFAULT_MAX_CALLS = 20


def decimal_usd(value: object) -> Decimal:
    """Interpret a finite provider JSON number as decimal currency, excluding bool."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError('Provider cost is unavailable; capped execution cannot continue')
    try:
        valid = isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError('Provider cost is unavailable; capped execution cannot continue')
    return Decimal(str(value))


def sum_usd(values: Iterable[object]) -> Decimal:
    """Sum reported currency exactly across the finite JSON float range."""
    with localcontext() as context:
        context.prec = 700
        return sum((decimal_usd(value) for value in values), Decimal(0))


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
        if max_cost_usd is not None:
            try:
                valid_cap = decimal_usd(max_cost_usd) > 0
            except ValueError:
                valid_cap = False
            if not valid_cap:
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

    def _remaining_cost(self, *, allow_exhausted: bool = False) -> float:
        """Fail closed on unreported cost; caller holds the budget lock."""
        if self.max_cost_usd is None:
            raise ValueError('A dollar ceiling is required')
        costs = []
        for row in self._attempts.values():
            usage = row['reported_usage']
            cost = usage.get('cost_usd') if isinstance(usage, dict) else None
            costs.append(cost)
        with localcontext() as context:
            context.prec = 700
            remaining = decimal_usd(self.max_cost_usd) - sum_usd(costs)
        if remaining < 0 or (remaining == 0 and not allow_exhausted):
            raise ValueError('Model dollar budget exhausted')
        return float(remaining)

    def remaining_cost_usd(self) -> float | None:
        """Return a serial dispatch ceiling, refusing outstanding unknown charges."""
        with self._lock:
            return None if self.max_cost_usd is None else self._remaining_cost()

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
                result.update(max_cost_usd=self.max_cost_usd, reported_cost_usd=float(sum_usd(known)),
                              unknown_cost_attempts=len(costs) - len(known))
            return result
