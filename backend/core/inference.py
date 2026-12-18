"""Inference limits shared by the stages of one pipeline run."""

import asyncio
import os
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from math import isfinite
from time import monotonic


def positive_limit(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


def _seconds(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if isfinite(value) and value > 0 else default


@dataclass(slots=True)
class InferenceBudget:
    max_llm_calls: int = 3
    total_seconds: float = 90.0
    synthesis_reserve: float = 30.0
    calls_used: int = field(default=0, init=False)
    seconds_used: float = field(default=0.0, init=False)
    exhausted: bool = field(default=False, init=False)

    @classmethod
    def for_request(cls, online: bool) -> "InferenceBudget":
        mode = "ONLINE" if online else "LOCAL"
        return cls(
            max_llm_calls=positive_limit("LLM_MAX_CALLS", 3),
            total_seconds=_seconds(f"LLM_{mode}_BUDGET_SEC", 45.0 if online else 90.0),
            synthesis_reserve=_seconds(f"LLM_{mode}_RESERVE_SEC", 15.0 if online else 30.0),
        )

    def allowance(self, *, reserve: bool, limit: float) -> float:
        available = self.total_seconds - self.seconds_used
        if reserve:
            available -= self.synthesis_reserve
        if self.calls_used + int(reserve) >= self.max_llm_calls or available <= 0 or limit <= 0:
            self.exhausted = True
            return 0.0
        return min(limit, available)

    def claim(self) -> bool:
        if self.calls_used >= self.max_llm_calls:
            self.exhausted = True
            return False
        self.calls_used += 1
        return True

    async def invoke[T](self, timeout: float, call: Callable[[], T]) -> T:
        if timeout <= 0 or not self.claim():
            raise TimeoutError
        started = monotonic()
        try:
            return await asyncio.wait_for(asyncio.to_thread(call), timeout)
        finally:
            self.seconds_used += monotonic() - started
            if self.seconds_used >= self.total_seconds:
                self.exhausted = True


current_budget: ContextVar[InferenceBudget | None] = ContextVar("inference_budget", default=None)
