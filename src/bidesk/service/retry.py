"""Retry timing shared by the read clients and the ERP outbox: full-jitter backoff that never undercuts Retry-After."""

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx


class RetriesExhausted(Exception):
    pass


@dataclass(frozen=True)
class RetryPolicy:
    """max_retries counts retries after the first request, so 4 means at most 5 requests."""

    max_retries: int = 4
    base_delay_seconds: float = 0.25
    max_delay_seconds: float = 8.0
    retry_statuses: frozenset[int] = frozenset({429, 503})


def retry_after_seconds(response: httpx.Response) -> float | None:
    # shortcut: only the delta-seconds form is parsed; an HTTP-date falls back to backoff. Parse dates if a real
    # system sends them.
    value = response.headers.get("Retry-After", "").strip()
    return float(value) if value.isdigit() else None


def retry_delay(
    policy: RetryPolicy, attempt: int, response: httpx.Response | None, random_source: random.Random
) -> float | None:
    """Seconds to wait before the next request, or None when Retry-After asks for longer than the policy allows."""
    retry_after = retry_after_seconds(response) if response is not None else None
    if retry_after is None:
        return random_source.uniform(0, min(policy.max_delay_seconds, policy.base_delay_seconds * 2**attempt))
    if retry_after > policy.max_delay_seconds:
        return None
    return retry_after + random_source.uniform(0, policy.base_delay_seconds)


@dataclass
class Retrier:
    """Retries idempotent reads on the policy's statuses and on transport errors."""

    policy: RetryPolicy = field(default_factory=RetryPolicy)
    sleep: Callable[[float], None] = time.sleep
    random_source: random.Random = field(default_factory=random.Random)

    def send(self, request: Callable[[], httpx.Response]) -> httpx.Response:
        for attempt in range(self.policy.max_retries + 1):
            try:
                response: httpx.Response | None = request()
            except httpx.TransportError as error:
                if attempt == self.policy.max_retries:
                    raise RetriesExhausted(f"{type(error).__name__} after {attempt + 1} requests") from error
                response = None
            if response is not None and response.status_code not in self.policy.retry_statuses:
                return response
            if attempt == self.policy.max_retries and response is not None:
                raise RetriesExhausted(f"HTTP {response.status_code} after {attempt + 1} requests")
            delay = retry_delay(self.policy, attempt, response, self.random_source)
            if delay is None:
                raise RetriesExhausted(f"Retry-After exceeds {self.policy.max_delay_seconds}s")
            self.sleep(delay)
        raise AssertionError("unreachable: the last attempt returns or raises")
