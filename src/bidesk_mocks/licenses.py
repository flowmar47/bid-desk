"""Mock state contractor-license board lookup (FICTIONAL), with an outage switch."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException, Response
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter

from bidesk.contracts.rules import LicenseRecord, LicenseStatus
from bidesk_mocks.faults import LICENSE_STATUS, FaultPlan, respond_to_fault

LICENSE_RECORDS_ADAPTER = TypeAdapter(list[LicenseRecord])


@dataclass
class OutageSwitch:
    down: bool = False


def status_as_of(record: LicenseRecord, as_of: date) -> LicenseStatus:
    """The period covering as_of decides; the latest-starting one wins on overlap. A date no period covers
    reads EXPIRED, because the holder was not licensed that day."""
    covering = [period for period in record.periods if period.start <= as_of <= period.end]
    state = max(covering, key=lambda period: period.start).status if covering else "EXPIRED"
    return LicenseStatus(
        license_number=record.license_number,
        holder_name=record.holder_name,
        license_class=record.license_class,
        status=state,
        as_of=as_of,
    )


def create_license_app(licenses_path: Path, outage: OutageSwitch, faults: FaultPlan | None = None) -> FastAPI:
    """licenses_path is deployments/<name>/registers/licenses.json. Flip outage.down to answer 503."""
    plan = faults or FaultPlan()
    records = {
        record.license_number: record for record in LICENSE_RECORDS_ADAPTER.validate_json(licenses_path.read_text())
    }
    app = FastAPI(title="Contractor license registry (mock, FICTIONAL)")

    @app.get("/licenses/{license_number}")
    async def get_license(license_number: str, as_of: date) -> Response:
        if (faulted := await respond_to_fault(plan.next_fault(LICENSE_STATUS))) is not None:
            return faulted
        if outage.down:
            return JSONResponse({"detail": "registry unavailable"}, status_code=503)
        record = records.get(license_number)
        if record is None:
            raise HTTPException(404, f"license {license_number} not found")
        return Response(status_as_of(record, as_of).model_dump_json(), media_type="application/json")

    return app
