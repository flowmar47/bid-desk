"""HTTP clients for the e-procurement portal and the license registry, implementing the Sources contract."""

import csv
from datetime import date
from pathlib import Path
from urllib.parse import quote

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, TypeAdapter

from bidesk.contracts.base import Contract
from bidesk.contracts.packet import Packet, ReceiptEntry, Solicitation, packet_digest
from bidesk.contracts.rules import LicenseRegistry, LicenseStatus, RegistryUnavailable, SuretySnapshot
from bidesk.service.retry import Retrier, RetriesExhausted

RECEIPT_LOG_ADAPTER = TypeAdapter(list[ReceiptEntry])


class PortalError(Exception):
    pass


class SubmissionMissing(PortalError):
    """The portal lists the submission but its packet answers 404. Never retried."""


class PortalUnavailable(PortalError):
    pass


class PacketIntegrityError(PortalError):
    pass


def _segment(value: str) -> str:
    """Identifiers can come from model output or callers; quoting keeps them inside one path segment."""
    return quote(value, safe="")


class SubmissionPage(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    solicitation_id: str
    page: int
    items: list[ReceiptEntry]
    next_page: int | None


class SuretyIndexEntry(Contract):
    file: str
    effective_from: date


def load_surety_snapshots(deployment_dir: Path) -> list[SuretySnapshot]:
    registers = deployment_dir / "registers"
    index = TypeAdapter(list[SuretyIndexEntry]).validate_python(
        yaml.safe_load((registers / "sureties_index.yaml").read_text())
    )
    snapshots = []
    for entry in index:
        with (registers / entry.file).open(newline="") as handle:
            names = [row["name"] for row in csv.DictReader(handle) if row.get("name")]
        snapshots.append(SuretySnapshot(effective_from=entry.effective_from, names=names))
    return sorted(snapshots, key=lambda snapshot: snapshot.effective_from)


class HttpLicenseRegistry:
    """LicenseRegistry over HTTP. Answers, including unknown numbers, are cached by (number, as_of); failures
    are not, so a recovered registry is asked again."""

    def __init__(self, client: httpx.Client, retrier: Retrier | None = None) -> None:
        self._client = client
        self._retrier = retrier or Retrier()
        self._cache: dict[tuple[str, date], LicenseStatus | None] = {}

    def status(self, license_number: str, as_of: date) -> LicenseStatus | None:
        key = (license_number, as_of)
        if key in self._cache:
            return self._cache[key]
        try:
            response = self._retrier.send(
                lambda: self._client.get(f"/licenses/{_segment(license_number)}", params={"as_of": as_of.isoformat()})
            )
        except RetriesExhausted as error:
            raise RegistryUnavailable(f"license registry unavailable: {error}") from error
        if response.status_code == 404:
            result = None
        elif response.status_code == 200:
            result = LicenseStatus.model_validate_json(response.content)
        else:
            raise RegistryUnavailable(f"license registry answered HTTP {response.status_code}")
        self._cache[key] = result
        return result


class PortalSources:
    """Sources backed by the portal over HTTP. Packets are addressed by submission on the portal, so packet()
    resolves through submissions already listed by receipt_log() or submissions(). Surety snapshots and the
    deployment directory are local configuration, not portal data."""

    def __init__(
        self,
        client: httpx.Client,
        deployment_dir: Path,
        license_registry: LicenseRegistry,
        retrier: Retrier | None = None,
    ) -> None:
        self._client = client
        self._deployment_dir = deployment_dir
        self._license_registry = license_registry
        self._retrier = retrier or Retrier()
        self._submission_by_packet: dict[str, str] = {}
        self._pages_by_url: dict[str, tuple[str, SubmissionPage]] = {}

    def _get(
        self, url: str, params: dict[str, str | int] | None = None, headers: dict[str, str] | None = None
    ) -> httpx.Response:
        try:
            return self._retrier.send(lambda: self._client.get(url, params=params, headers=headers))
        except RetriesExhausted as error:
            raise PortalUnavailable(f"GET {url}: {error}") from error

    def _index(self, entries: list[ReceiptEntry]) -> None:
        self._submission_by_packet.update({entry.packet_id: entry.submission_id for entry in entries})

    def solicitation(self, solicitation_id: str) -> Solicitation:
        response = self._get(f"/solicitations/{_segment(solicitation_id)}")
        if response.status_code != 200:
            raise PortalError(f"solicitation {solicitation_id}: HTTP {response.status_code}")
        return Solicitation.model_validate_json(response.content)

    def submissions(self, solicitation_id: str) -> list[ReceiptEntry]:
        """Walks every page. A page fetched before is revalidated with If-None-Match, and a 304 reuses it."""
        entries: list[ReceiptEntry] = []
        page_number: int | None = 1
        while page_number is not None:
            url = f"/solicitations/{_segment(solicitation_id)}/submissions?page={page_number}"
            cached = self._pages_by_url.get(url)
            response = self._get(url, headers={"If-None-Match": cached[0]} if cached else None)
            if response.status_code == 304 and cached:
                page = cached[1]
            elif response.status_code == 200:
                page = SubmissionPage.model_validate_json(response.content)
                self._pages_by_url[url] = (response.headers.get("ETag", ""), page)
            else:
                raise PortalError(f"submissions for {solicitation_id}: HTTP {response.status_code}")
            entries.extend(page.items)
            page_number = page.next_page
        self._index(entries)
        return entries

    def receipt_log(self, solicitation_id: str) -> list[ReceiptEntry]:
        response = self._get("/receipt-log", params={"solicitation_id": solicitation_id})
        if response.status_code != 200:
            raise PortalError(f"receipt log for {solicitation_id}: HTTP {response.status_code}")
        entries = RECEIPT_LOG_ADAPTER.validate_json(response.content)
        self._index(entries)
        return entries

    def packet(self, packet_id: str) -> Packet:
        submission_id = self._submission_by_packet.get(packet_id)
        if submission_id is None:
            raise PortalError(f"packet {packet_id} is in no listed submission; list its solicitation first")
        response = self._get(f"/submissions/{_segment(submission_id)}/packet")
        if response.status_code == 404:
            raise SubmissionMissing(f"submission {submission_id} is listed but its packet {packet_id} is missing")
        if response.status_code != 200:
            raise PortalError(f"packet {packet_id}: HTTP {response.status_code}")
        packet = Packet.model_validate_json(response.content)
        if packet.packet_id != packet_id or packet.sha256 != packet_digest(packet.pages):
            raise PacketIntegrityError(f"packet {packet_id} from submission {submission_id} failed its digest check")
        return packet

    def license_registry(self) -> LicenseRegistry:
        return self._license_registry

    def surety_snapshots(self) -> list[SuretySnapshot]:
        return load_surety_snapshots(self._deployment_dir)

    def deployment_dir(self) -> Path:
        return self._deployment_dir
