"""Mock ERP contract-management module: award recommendations behind a required Idempotency-Key."""

import threading

import anyio
from fastapi import FastAPI, Header, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, JsonValue

from bidesk.contracts.base import canonical_json, sha256_hex
from bidesk_mocks.faults import ERP_AWARD, FaultPlan, respond_to_fault

REPLAYED_HEADER = "Idempotent-Replayed"


class AwardRecord(BaseModel):
    record_id: str
    idempotency_key: str
    body_sha256: str
    received: dict[str, JsonValue]


class ErpStore:
    """Committed award records, kept outside the app so tests can count them."""

    def __init__(self) -> None:
        self.records: list[AwardRecord] = []
        self.by_key: dict[str, AwardRecord] = {}
        self.lock = threading.Lock()


def create_erp_app(store: ErpStore, faults: FaultPlan | None = None) -> FastAPI:
    """Same key and same body replays the original 201; same key with a different body answers 409.
    Bodies are compared by canonical JSON digest, so key order and whitespace do not matter."""
    plan = faults or FaultPlan()
    app = FastAPI(title="Quillfield ERP contract management (mock, FICTIONAL)")

    @app.post("/award-recommendations")
    async def post_award(body: dict[str, JsonValue], idempotency_key: str | None = Header(default=None)) -> Response:
        if not idempotency_key:
            return JSONResponse({"detail": "Idempotency-Key header is required"}, status_code=400)
        if not isinstance(body.get("solicitation_id"), str):
            return JSONResponse({"detail": "solicitation_id is required"}, status_code=422)
        fault = plan.next_fault(ERP_AWARD)
        if (faulted := await respond_to_fault(fault)) is not None:
            return faulted
        body_sha256 = sha256_hex(canonical_json(body))
        with store.lock:
            existing = store.by_key.get(idempotency_key)
            if existing is None:
                record = AwardRecord(
                    record_id=f"AWD-{len(store.records) + 1:04d}",
                    idempotency_key=idempotency_key,
                    body_sha256=body_sha256,
                    received=body,
                )
                store.records.append(record)
                store.by_key[idempotency_key] = record
        if existing is not None:
            if existing.body_sha256 != body_sha256:
                return JSONResponse(
                    {"detail": "Idempotency-Key reused with a different body", "record_id": existing.record_id},
                    status_code=409,
                )
            return Response(
                existing.model_dump_json(),
                status_code=201,
                media_type="application/json",
                headers={REPLAYED_HEADER: "true"},
            )
        if fault is not None and fault.kind == "commit_then_timeout":
            await anyio.sleep(fault.delay_seconds)
        return Response(record.model_dump_json(), status_code=201, media_type="application/json")

    @app.get("/award-recommendations")
    async def list_awards() -> list[AwardRecord]:
        return list(store.records)

    return app
