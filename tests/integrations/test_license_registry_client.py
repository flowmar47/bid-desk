import random
from datetime import date
from pathlib import Path

import pytest

from bidesk.contracts.rules import RegistryUnavailable
from bidesk.service.portal_client import HttpLicenseRegistry
from bidesk.service.retry import Retrier, RetryPolicy
from bidesk_mocks.faults import LICENSE_STATUS, Fault, FaultPlan
from bidesk_mocks.licenses import OutageSwitch, create_license_app
from bidesk_mocks.transport import in_process_client
from tests.integrations.factories import write_deployment_dir

OPENING_DATE = date(2026, 3, 10)


def build(tmp_path: Path, faults: FaultPlan | None = None) -> tuple[HttpLicenseRegistry, OutageSwitch, list[str]]:
    outage = OutageSwitch()
    licenses_path = write_deployment_dir(tmp_path) / "registers" / "licenses.json"
    client = in_process_client(create_license_app(licenses_path, outage, faults), base_url="http://licenses")
    requested: list[str] = []
    client.event_hooks = {"request": [lambda request: requested.append(str(request.url))]}
    retrier = Retrier(RetryPolicy(), sleep=lambda seconds: None, random_source=random.Random(3))
    return HttpLicenseRegistry(client, retrier), outage, requested


def test_status_as_of_the_opening_date(tmp_path: Path) -> None:
    registry, _, _ = build(tmp_path)
    active = registry.status("1048213", OPENING_DATE)
    assert active is not None
    assert (active.status, active.license_class, active.as_of) == ("ACTIVE", "A", OPENING_DATE)
    expired = registry.status("2290017", OPENING_DATE)
    assert expired is not None and expired.status == "EXPIRED"
    suspended = registry.status("3301442", OPENING_DATE)
    assert suspended is not None and suspended.status == "SUSPENDED"


def test_unknown_number_is_none_and_cached_by_number_and_date(tmp_path: Path) -> None:
    registry, _, requested = build(tmp_path)
    assert registry.status("9999999", OPENING_DATE) is None
    assert registry.status("9999999", OPENING_DATE) is None
    registry.status("1048213", OPENING_DATE)
    registry.status("1048213", OPENING_DATE)
    registry.status("1048213", date(2025, 6, 1))
    assert len(requested) == 3


def test_outage_raises_registry_unavailable_and_is_not_cached(tmp_path: Path) -> None:
    registry, outage, requested = build(tmp_path)
    outage.down = True
    with pytest.raises(RegistryUnavailable, match="HTTP 503 after 5 requests"):
        registry.status("1048213", OPENING_DATE)
    assert len(requested) == 5
    outage.down = False
    status = registry.status("1048213", OPENING_DATE)
    assert status is not None and status.status == "ACTIVE"


def test_rate_limit_is_retried(tmp_path: Path) -> None:
    registry, _, requested = build(tmp_path, FaultPlan({LICENSE_STATUS: [Fault(kind="rate_limited")]}))
    assert registry.status("1048213", OPENING_DATE) is not None
    assert len(requested) == 2


def test_license_number_stays_inside_one_path_segment(tmp_path: Path) -> None:
    registry, _, requested = build(tmp_path)
    assert registry.status("../solicitations/x", OPENING_DATE) is None
    assert requested[0].startswith("http://licenses/licenses/..%2Fsolicitations%2Fx?")
