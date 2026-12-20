"""Keyed recordings of real model calls, the recorder wrapper and strict replay with no live fallback."""

import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from bidesk.contracts.base import canonical_json, sha256_hex
from bidesk.contracts.provider import (
    ExtractionRequest,
    Provider,
    ProviderName,
    ProviderResult,
    Recording,
    StaleRecording,
    recording_path,
)


def _rerecord_hint(request: ExtractionRequest) -> str:
    return f"{request.config_id}/{request.packet_id}; run make record (needs a logged-in claude CLI)"


class RecordingStore:
    def __init__(self, root: Path) -> None:
        self.root = root

    def path_for(self, request: ExtractionRequest) -> Path:
        return recording_path(self.root, request.config_id, request.key())

    def save(self, request: ExtractionRequest, result: ProviderResult) -> Path:
        recording = Recording(
            key=request.key(),
            config_id=request.config_id,
            model_alias=request.model_alias,
            prompt_version=request.prompt_version,
            system_prompt_sha256=sha256_hex(request.system_prompt),
            user_prompt_sha256=sha256_hex(request.user_prompt),
            json_schema_sha256=sha256_hex(canonical_json(request.json_schema)),
            packet_id=request.packet_id,
            packet_sha256=request.packet_sha256,
            repeat=request.repeat,
            recorded_at=datetime.now(UTC),
            result=result,
        )
        path = self.path_for(request)
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(recording.model_dump_json(indent=2))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_name, path)
        except BaseException:
            Path(temporary_name).unlink(missing_ok=True)
            raise
        return path

    def exists(self, request: ExtractionRequest) -> bool:
        return self.path_for(request).is_file()

    def load(self, request: ExtractionRequest) -> Recording:
        path = self.path_for(request)
        if not path.is_file():
            raise StaleRecording(f"missing recording for {_rerecord_hint(request)}")
        recording = Recording.model_validate_json(path.read_text(encoding="utf-8"))
        expected = {
            "key": request.key(),
            "system_prompt_sha256": sha256_hex(request.system_prompt),
            "user_prompt_sha256": sha256_hex(request.user_prompt),
            "json_schema_sha256": sha256_hex(canonical_json(request.json_schema)),
            "packet_sha256": request.packet_sha256,
        }
        stored = {
            "key": recording.key,
            "system_prompt_sha256": recording.system_prompt_sha256,
            "user_prompt_sha256": recording.user_prompt_sha256,
            "json_schema_sha256": recording.json_schema_sha256,
            "packet_sha256": recording.packet_sha256,
        }
        mismatched = sorted(name for name, value in expected.items() if stored[name] != value)
        if mismatched:
            raise StaleRecording(f"stale recording ({', '.join(mismatched)} differ) for {_rerecord_hint(request)}")
        return recording

    def iter_config(self, config_id: str) -> list[Recording]:
        return [
            Recording.model_validate_json(path.read_text(encoding="utf-8"))
            for path in sorted((self.root / config_id).glob("*.json"))
        ]


class RecordingProvider:
    """Every result from the inner provider is saved, model failures included. ProviderUnavailable propagates before
    anything is saved, so a call that never reached a model is made again on the next run."""

    def __init__(self, inner: Provider, store: RecordingStore) -> None:
        self.inner = inner
        self.store = store
        self.name: ProviderName = inner.name

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        result = self.inner.extract(request)
        self.store.save(request, result)
        return result


class ReplayProvider:
    """Strict lookup by request key. A missing or stale recording raises StaleRecording; there is no live fallback."""

    name: ProviderName = "replay"

    def __init__(self, store: RecordingStore) -> None:
        self.store = store

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        return self.store.load(request).result
