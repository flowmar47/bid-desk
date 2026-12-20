"""FastAPI service for the solicitation review workflow. Deploy-ready, not deployed.

Mock auth only: the officer identity is read from a configured request header (default X-Bidesk-Officer) and
trusted as sent. A real deployment would sit behind the city's identity-aware proxy, which authenticates the user,
sets that header and strips any copy a client sends. Nothing here authenticates anyone.

Persistence is SQLite: worksheets (WorksheetStore) and the ERP outbox (Outbox) share one database file, and
decision logs are the core's per-solicitation JSONL files. shortcut: one SQLite file serves a single instance;
to run several, move the three stores to Postgres with the same tables and one transaction per operation.

Endpoints are plain `def` so FastAPI runs them in worker threads: the review pipeline and the outbox drain block
on HTTP, and the in-process mock transport must not run inside an event loop. For the same reason the background
outbox drainer, started by the application lifespan, is a thread.
"""

import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol

import httpx
from fastapi import FastAPI, HTTPException, Path, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import JsonValue

from bidesk.contracts.base import GENESIS_HASH, Contract
from bidesk.contracts.results import (
    Decision,
    DecisionAction,
    DecisionInput,
    GuardBlocked,
    GuardResult,
    PacketStatus,
    StaleWorksheet,
    Worksheet,
)
from bidesk.core.decisions import OFFICER_PREFIX, WORKSHEET_PROPOSER, is_officer_id
from bidesk.core.pipeline import SOLICITATION_ID_PATTERN
from bidesk.service.outbox import Outbox, OutboxConflict, OutboxState, idempotency_key
from bidesk.service.store import WorksheetStore

SolicitationId = Annotated[str, Path(pattern=SOLICITATION_ID_PATTERN)]
AWARD_STATUS_CODES: dict[OutboxState, int] = {
    "SENT": 200,
    "PENDING": 202,
    "PENDING_RETRY": 202,
    "FAILED_NEEDS_HUMAN": 502,
}


class DecisionLogLike(Protocol):
    def append(self, worksheet: Worksheet, decision_input: DecisionInput, ts: datetime | None = None) -> Decision: ...

    def entries(self) -> list[Decision]: ...

    def verify_chain(self) -> bool: ...


@dataclass(frozen=True)
class ServiceDependencies:
    """Everything the service does beyond HTTP plumbing is injected. draft_memo takes (worksheet, current
    decisions, signoff) with the rulebook already bound, and must give the same text for the same inputs.
    rejected_decision_errors are answered with 422 (core: InvalidDecision); conflicting_decision_errors with 409
    (core: StaleWorksheet, DecisionLogCorrupt); refused_review_errors with 409 (core: SolicitationMismatch,
    StaleRecording). POST /award makes at most one delivery attempt for its own award; the lifespan drainer makes
    the next attempt at every due award each outbox_drain_interval_seconds."""

    review: Callable[[str], Worksheet]
    decision_log: Callable[[str], DecisionLogLike]
    current_decisions: Callable[[Worksheet, list[Decision]], dict[str, Decision]]
    guard: Callable[[Worksheet, list[Decision]], GuardResult]
    draft_memo: Callable[[Worksheet, list[Decision], str], str]
    worksheets: WorksheetStore
    outbox: Outbox
    erp_client: httpx.Client
    render_worksheet_html: Callable[[Worksheet, list[Decision], GuardResult], str] | None = None
    officer_header: str = "X-Bidesk-Officer"
    rejected_decision_errors: tuple[type[Exception], ...] = (ValueError,)
    conflicting_decision_errors: tuple[type[Exception], ...] = (StaleWorksheet,)
    refused_review_errors: tuple[type[Exception], ...] = ()
    outbox_drain_interval_seconds: float = 5.0


class ReviewSummary(Contract):
    solicitation_id: str
    worksheet_hash: str
    previous_worksheet_hash: str | None
    rulebook_revision: str
    packet_status: dict[str, PacketStatus]
    finding_count: int


class DecisionRequest(Contract):
    """worksheet_hash is the worksheet the officer was looking at; a decision made from a superseded one is refused."""

    worksheet_hash: str
    finding_id: str
    action: DecisionAction
    clause_id: str | None = None
    reason: str | None = None
    distinguishing_reason: str | None = None


class AwardRecommendation(Contract):
    solicitation_id: str
    worksheet_hash: str
    rulebook_revision: str
    decision_log_head: str
    signoff_officer_id: str
    memo_markdown: str


class AwardResponse(Contract):
    idempotency_key: str
    state: OutboxState
    attempts: int
    erp_record: dict[str, JsonValue] | None


def drain_until_stopped(dependencies: ServiceDependencies, stop: threading.Event) -> None:
    """Retries PENDING and PENDING_RETRY awards without waiting for another award request. Each tick makes one
    attempt per due award and never sleeps inside the outbox, so stopping waits for at most one tick's sends. A
    failed tick is logged and tried again on the next one rather than ending the thread."""
    while True:
        try:
            dependencies.outbox.deliver_due(dependencies.erp_client)
        except Exception:
            logging.getLogger(__name__).exception("ERP outbox drain failed; retrying on the next tick")
        if stop.wait(dependencies.outbox_drain_interval_seconds):
            return


def create_app(dependencies: ServiceDependencies) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        stop = threading.Event()
        drainer = threading.Thread(
            target=drain_until_stopped, args=(dependencies, stop), name="erp-outbox-drainer", daemon=True
        )
        drainer.start()
        try:
            yield
        finally:
            stop.set()
            drainer.join()

    app = FastAPI(title="bid-desk review service (FICTIONAL reference engagement)", lifespan=lifespan)

    def officer_identity(request: Request) -> str:
        officer_id = request.headers.get(dependencies.officer_header)
        if not officer_id:
            raise HTTPException(401, f"missing {dependencies.officer_header} header (mock auth)")
        if not is_officer_id(officer_id):
            raise HTTPException(
                403,
                f"{dependencies.officer_header} must be '{OFFICER_PREFIX}' and a name of letters, digits, . _ or -",
            )
        return officer_id

    def stored_worksheet(solicitation_id: str) -> Worksheet:
        worksheet = dependencies.worksheets.get(solicitation_id)
        if worksheet is None:
            raise HTTPException(404, f"solicitation {solicitation_id} has not been reviewed")
        return worksheet

    def guard_state(worksheet: Worksheet, log: DecisionLogLike) -> tuple[list[Decision], list[Decision], GuardResult]:
        entries = log.entries()
        current = list(dependencies.current_decisions(worksheet, entries).values())
        return entries, current, dependencies.guard(worksheet, current)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/solicitations/{solicitation_id}/review")
    def review(solicitation_id: SolicitationId, request: Request) -> ReviewSummary:
        officer_identity(request)
        previous = dependencies.worksheets.get(solicitation_id)
        try:
            worksheet = dependencies.review(solicitation_id)
        except FileNotFoundError as error:
            raise HTTPException(404, f"no solicitation {solicitation_id}") from error
        except dependencies.refused_review_errors as error:
            raise HTTPException(409, str(error)) from error
        if worksheet.solicitation_id != solicitation_id:
            raise HTTPException(
                409, f"requested {solicitation_id} but the review produced {worksheet.solicitation_id}; not stored"
            )
        dependencies.worksheets.save(worksheet)
        return ReviewSummary(
            solicitation_id=worksheet.solicitation_id,
            worksheet_hash=worksheet.worksheet_hash,
            previous_worksheet_hash=previous.worksheet_hash if previous else None,
            rulebook_revision=worksheet.rulebook_revision,
            packet_status=worksheet.packet_status,
            finding_count=len(worksheet.findings),
        )

    @app.get("/solicitations/{solicitation_id}/worksheet")
    def get_worksheet(solicitation_id: SolicitationId, request: Request) -> Response:
        worksheet = stored_worksheet(solicitation_id)
        renderer = dependencies.render_worksheet_html
        if renderer is not None and "text/html" in request.headers.get("accept", ""):
            _, current, guard_result = guard_state(worksheet, dependencies.decision_log(solicitation_id))
            return HTMLResponse(renderer(worksheet, current, guard_result))
        return Response(worksheet.model_dump_json(), media_type="application/json")

    @app.post("/solicitations/{solicitation_id}/decisions", status_code=201)
    def post_decision(solicitation_id: SolicitationId, decision: DecisionRequest, request: Request) -> Decision:
        officer_id = officer_identity(request)
        worksheet = stored_worksheet(solicitation_id)
        if decision.worksheet_hash != worksheet.worksheet_hash:
            raise HTTPException(
                409, f"worksheet {decision.worksheet_hash} is stale; the current one is {worksheet.worksheet_hash}"
            )
        if decision.finding_id not in {finding.finding_id for finding in worksheet.findings}:
            raise HTTPException(404, f"no finding {decision.finding_id!r} in worksheet {worksheet.worksheet_hash}")
        decision_input = DecisionInput(**decision.model_dump(), officer_id=officer_id, proposer_id=WORKSHEET_PROPOSER)
        try:
            return dependencies.decision_log(solicitation_id).append(worksheet, decision_input)
        except dependencies.conflicting_decision_errors as error:
            raise HTTPException(409, str(error)) from error
        except dependencies.rejected_decision_errors as error:
            raise HTTPException(422, str(error)) from error

    @app.post("/solicitations/{solicitation_id}/award")
    def post_award(solicitation_id: SolicitationId, request: Request, response: Response) -> AwardResponse:
        officer_id = officer_identity(request)
        worksheet = stored_worksheet(solicitation_id)
        log = dependencies.decision_log(solicitation_id)
        if not log.verify_chain():
            raise HTTPException(409, "decision log hash chain does not verify; award refused")
        entries, current, guard_result = guard_state(worksheet, log)
        # An unkeyed chain still verifies after its newest lines are dropped; the heads earlier awards recorded in
        # the outbox are the only witness of what the log held.
        chain_hashes = {GENESIS_HASH, *(entry.hash for entry in entries)}
        missing = [
            entry.decision_log_head
            for entry in dependencies.outbox.entries(solicitation_id)
            if entry.decision_log_head not in chain_hashes
        ]
        if missing:
            raise HTTPException(
                409,
                f"decision log no longer holds head {missing[0][:12]} that an earlier award recorded; it was truncated"
                " or rewritten, award refused",
            )
        if not guard_result.clear:
            raise HTTPException(
                409, {"message": "equal-treatment guard is open", "guard": guard_result.model_dump(mode="json")}
            )
        head = entries[-1].hash if entries else GENESIS_HASH
        key = idempotency_key(solicitation_id, worksheet.worksheet_hash, head)
        existing = dependencies.outbox.get(key)
        if existing is not None and existing.payload.get("worksheet_hash") != worksheet.worksheet_hash:
            raise HTTPException(409, f"outbox entry {key[:12]} names a different worksheet; award refused")
        # Replaying an old SENT record after another worksheet's award would tell the officer this worksheet's award
        # stands while the ERP's newest record for the solicitation is the other one.
        if existing is not None and existing.state == "SENT":
            superseding = [
                entry
                for entry in dependencies.outbox.entries(solicitation_id)
                if entry.created_at > existing.created_at
                and entry.payload.get("worksheet_hash") != worksheet.worksheet_hash
            ]
            if superseding:
                newest = superseding[-1]
                raise HTTPException(
                    409,
                    f"the ERP's latest award record for {solicitation_id} may be for another worksheet: outbox entry"
                    f" {newest.idempotency_key[:12]} ({newest.state}) names a different worksheet and is newer than"
                    " this worksheet's SENT award; award refused",
                )
        if existing is None:
            try:
                memo = dependencies.draft_memo(worksheet, current, officer_id)
                recommendation = AwardRecommendation(
                    solicitation_id=solicitation_id,
                    worksheet_hash=worksheet.worksheet_hash,
                    rulebook_revision=worksheet.rulebook_revision,
                    decision_log_head=head,
                    signoff_officer_id=officer_id,
                    memo_markdown=memo,
                )
                dependencies.outbox.enqueue(
                    solicitation_id, worksheet.worksheet_hash, head, recommendation.model_dump(mode="json")
                )
            except GuardBlocked as error:
                raise HTTPException(
                    409, {"message": str(error), "guard": error.result.model_dump(mode="json")}
                ) from error
            except OutboxConflict as error:
                raise HTTPException(409, str(error)) from error
        dependencies.outbox.deliver_due(dependencies.erp_client, key)
        entry = dependencies.outbox.require(key)
        response.status_code = AWARD_STATUS_CODES[entry.state]
        return AwardResponse(idempotency_key=key, state=entry.state, attempts=entry.attempts, erp_record=entry.response)

    return app
