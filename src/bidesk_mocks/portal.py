"""Mock e-procurement portal serving solicitations, submissions, packets and the receipt log from a data directory."""

from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, TypeAdapter

from bidesk.contracts.base import sha256_hex
from bidesk.contracts.packet import Packet, ReceiptEntry, Solicitation
from bidesk_mocks.faults import (
    PORTAL_PACKET,
    PORTAL_RECEIPT_LOG,
    PORTAL_SOLICITATION,
    PORTAL_SUBMISSIONS,
    FaultPlan,
    respond_to_fault,
)

RECEIPT_LOG_ADAPTER = TypeAdapter(list[ReceiptEntry])


class SubmissionPage(BaseModel):
    solicitation_id: str
    page: int
    items: list[ReceiptEntry]
    next_page: int | None


def create_portal_app(data_dir: Path, faults: FaultPlan | None = None, page_size: int = 3) -> FastAPI:
    """data_dir follows docs/design/contracts.md section 1. Files are read per request."""
    plan = faults or FaultPlan()
    app = FastAPI(title="Quillfield e-procurement portal (mock, FICTIONAL)")

    def load_solicitation(solicitation_id: str) -> Solicitation:
        path = data_dir / "solicitations" / f"{solicitation_id}.json"
        if not path.is_file():
            raise HTTPException(404, f"solicitation {solicitation_id} not found")
        return Solicitation.model_validate_json(path.read_text())

    def load_receipt_log() -> list[ReceiptEntry]:
        entries = RECEIPT_LOG_ADAPTER.validate_json((data_dir / "receipt_log.json").read_text())
        return sorted(entries, key=lambda entry: (entry.received_at, entry.submission_id))

    @app.get("/solicitations/{solicitation_id}")
    async def get_solicitation(solicitation_id: str) -> Response:
        if (faulted := await respond_to_fault(plan.next_fault(PORTAL_SOLICITATION))) is not None:
            return faulted
        return Response(load_solicitation(solicitation_id).model_dump_json(), media_type="application/json")

    @app.get("/solicitations/{solicitation_id}/submissions")
    async def list_submissions(
        solicitation_id: str, page: int = 1, if_none_match: str | None = Header(default=None)
    ) -> Response:
        if (faulted := await respond_to_fault(plan.next_fault(PORTAL_SUBMISSIONS))) is not None:
            return faulted
        load_solicitation(solicitation_id)
        entries = [entry for entry in load_receipt_log() if entry.solicitation_id == solicitation_id]
        start = (page - 1) * page_size
        if page < 1 or (start >= len(entries) and page != 1):
            raise HTTPException(404, f"page {page} out of range")
        has_more = start + page_size < len(entries)
        body = SubmissionPage(
            solicitation_id=solicitation_id,
            page=page,
            items=entries[start : start + page_size],
            next_page=page + 1 if has_more else None,
        ).model_dump_json()
        etag = f'"{sha256_hex(body)}"'
        if if_none_match == etag:
            return Response(status_code=304, headers={"ETag": etag})
        return Response(body, media_type="application/json", headers={"ETag": etag})

    @app.get("/submissions/{submission_id}/packet")
    async def get_packet(submission_id: str) -> Response:
        if (faulted := await respond_to_fault(plan.next_fault(PORTAL_PACKET))) is not None:
            return faulted
        entry = next((entry for entry in load_receipt_log() if entry.submission_id == submission_id), None)
        if entry is None:
            raise HTTPException(404, f"submission {submission_id} not found")
        path = data_dir / "packets" / f"{entry.packet_id}.json"
        if not path.is_file():
            raise HTTPException(404, f"packet for submission {submission_id} not found")
        return Response(Packet.model_validate_json(path.read_text()).model_dump_json(), media_type="application/json")

    @app.get("/receipt-log")
    async def get_receipt_log(solicitation_id: str | None = None) -> Response:
        if (faulted := await respond_to_fault(plan.next_fault(PORTAL_RECEIPT_LOG))) is not None:
            return faulted
        entries = [entry for entry in load_receipt_log() if solicitation_id in (None, entry.solicitation_id)]
        return Response(RECEIPT_LOG_ADAPTER.dump_json(entries), media_type="application/json")

    return app
