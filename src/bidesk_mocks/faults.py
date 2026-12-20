"""Deterministic fault plan shared by the mocks: each request to an operation consumes the next planned fault."""

from collections import deque
from collections.abc import Mapping, Sequence
from typing import Literal

import anyio
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

FaultKind = Literal["rate_limited", "unavailable", "timeout", "commit_then_timeout"]

PORTAL_SOLICITATION = "portal.solicitation"
PORTAL_SUBMISSIONS = "portal.submissions"
PORTAL_PACKET = "portal.packet"
PORTAL_RECEIPT_LOG = "portal.receipt_log"
LICENSE_STATUS = "licenses.status"
ERP_AWARD = "erp.award"


class Fault(BaseModel):
    """rate_limited answers 429 with Retry-After, unavailable answers 503, timeout stalls before doing any work,
    and commit_then_timeout (ERP only) commits the record and then stalls past the client's read timeout."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: FaultKind
    retry_after_seconds: int = 1
    delay_seconds: float = 5.0


class FaultPlan:
    """A None entry lets that request through. Once an operation's queue is empty, every request goes through."""

    def __init__(self, plan: Mapping[str, Sequence[Fault | None]] | None = None) -> None:
        self._queues: dict[str, deque[Fault | None]] = {
            operation: deque(faults) for operation, faults in (plan or {}).items()
        }

    def next_fault(self, operation: str) -> Fault | None:
        queue = self._queues.get(operation)
        return queue.popleft() if queue else None

    def remaining(self, operation: str) -> int:
        return len(self._queues.get(operation, ()))


async def respond_to_fault(fault: Fault | None) -> JSONResponse | None:
    """Applies a fault that strikes before the request does any work. None means carry on."""
    if fault is None or fault.kind == "commit_then_timeout":
        return None
    if fault.kind == "rate_limited":
        return JSONResponse(
            {"detail": "rate limited"}, status_code=429, headers={"Retry-After": str(fault.retry_after_seconds)}
        )
    if fault.kind == "unavailable":
        return JSONResponse({"detail": "service unavailable"}, status_code=503)
    await anyio.sleep(fault.delay_seconds)
    return None
