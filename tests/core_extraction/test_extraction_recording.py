import json
import os
from pathlib import Path

import pytest

from bidesk.contracts.provider import (
    ExtractionRequest,
    ProviderName,
    ProviderResult,
    ProviderUnavailable,
    StaleRecording,
    recording_path,
)
from bidesk.core.prompts import build_extraction_request
from bidesk.core.providers import FakeProvider, RecordingProvider, RecordingStore, ReplayProvider
from tests.core_extraction.extraction_builders import body_json, make_packet, make_result, make_solicitation


def request_for(packet_id: str = "PKT-TEST-01", repeat: int = 0) -> ExtractionRequest:
    return build_extraction_request(
        make_packet(packet_id),
        make_solicitation(),
        config_id="C2",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version="v2",
        repeat=repeat,
    )


def test_save_then_load_round_trips_at_the_contract_path(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    request = request_for()
    result = make_result(body_json())
    path = store.save(request, result)
    assert path == recording_path(tmp_path, "C2", request.key())
    assert store.exists(request)
    recording = store.load(request)
    assert recording.result == result
    assert recording.packet_id == "PKT-TEST-01"
    assert recording.recorded_at.tzinfo is not None
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


def test_replay_is_strict_and_names_the_recorder(tmp_path: Path) -> None:
    replay = ReplayProvider(RecordingStore(tmp_path))
    with pytest.raises(
        StaleRecording, match=r"missing recording for C2/PKT-TEST-01; run make record \(needs a logged-in claude CLI\)"
    ):
        replay.extract(request_for())


def test_replay_returns_the_recorded_result_for_the_same_request(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    store.save(request_for(), make_result(body_json()))
    assert ReplayProvider(store).extract(request_for()).structured == body_json()
    with pytest.raises(StaleRecording):
        ReplayProvider(store).extract(request_for(repeat=1))


def test_a_recording_whose_hashes_no_longer_match_is_stale(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    request = request_for()
    path = store.save(request, make_result(body_json()))
    stored = json.loads(path.read_text())
    stored["user_prompt_sha256"] = "0" * 64
    path.write_text(json.dumps(stored))
    with pytest.raises(StaleRecording, match="user_prompt_sha256"):
        store.load(request)


def test_failed_write_leaves_no_partial_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = RecordingStore(tmp_path)

    def failing_replace(source: str, destination: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError, match="disk full"):
        store.save(request_for(), make_result(body_json()))
    assert list((tmp_path / "C2").iterdir()) == []


def test_resave_replaces_the_recording_atomically(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    store.save(request_for(), make_result(None, error="first"))
    store.save(request_for(), make_result(body_json()))
    assert store.load(request_for()).result.error is None
    assert len(list((tmp_path / "C2").iterdir())) == 1


def test_recording_provider_saves_every_result_including_failures(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    inner = FakeProvider({"PKT-A": make_result(body_json()), "PKT-B": make_result(None, error="timed out after 600s")})
    recorder = RecordingProvider(inner, store)
    assert recorder.name == "fake"
    recorder.extract(request_for("PKT-A"))
    recorder.extract(request_for("PKT-B"))
    assert sorted(recording.packet_id for recording in store.iter_config("C2")) == ["PKT-A", "PKT-B"]
    assert store.iter_config("C9") == []


class UnreachableProvider:
    name: ProviderName = "fake"

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        raise ProviderUnavailable("claude exited 1 without a result: Not logged in")


def test_a_call_that_never_reached_a_model_is_not_saved(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path)
    with pytest.raises(ProviderUnavailable):
        RecordingProvider(UnreachableProvider(), store).extract(request_for())
    assert not store.exists(request_for())
    assert store.iter_config("C2") == []
