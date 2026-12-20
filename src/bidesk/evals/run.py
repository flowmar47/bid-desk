"""bidesk eval: replays every enabled config offline through the real pipeline, grades it and writes results.json."""

from dataclasses import dataclass, field
from pathlib import Path

from bidesk.contracts.base import canonical_json, sha256_hex
from bidesk.contracts.evals import Labels, PacketReview, Proportion, Split
from bidesk.contracts.packet import Packet, ReceiptEntry, Solicitation
from bidesk.contracts.provider import (
    ExtractionRequest,
    Provider,
    ProviderResult,
    Recording,
    StaleRecording,
)
from bidesk.contracts.results import Worksheet
from bidesk.contracts.rules import LicenseRegistry, SuretySnapshot
from bidesk.core.pipeline import review_packet, review_solicitation
from bidesk.core.providers.oracle import OracleProvider
from bidesk.core.providers.recording import RecordingStore, ReplayProvider
from bidesk.core.providers.regex_baseline import RegexBaselineProvider
from bidesk.evals import baseline
from bidesk.evals.configs import RECORDINGS_PATH, EvalConfig, EvalSources, load_eval_configs, open_sources
from bidesk.evals.graders import grade, grade_guard, grade_stability, operating_counts, operating_metrics
from bidesk.evals.graders.outcomes import StabilityAgreement
from bidesk.evals.labels import labels_digest, load_labels
from bidesk.evals.record import NULL_PROBE_CONFIG_ID
from bidesk.evals.results import (
    RESULTS_PATH,
    STABILITY_CONFIG_IDS,
    ConfigRun,
    EvaluationRun,
    build_results,
    results_text,
    write_results,
)


class CountingReplayProvider(ReplayProvider):
    """Strict replay that keeps going past a missing or stale recording: the request is counted and fails its packet,
    so one run reports every missing key instead of stopping at the first. The count is a lower bound, since a
    schema-repair request is only issued after its first response replays."""

    def __init__(self, store: RecordingStore) -> None:
        super().__init__(store)
        self.missing_keys: set[str] = set()
        self.replayed: dict[str, Recording] = {}

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        try:
            recording = self.store.load(request)
        except StaleRecording as error:
            self.missing_keys.add(request.key())
            return ProviderResult(
                structured=None,
                raw={},
                resolved_model_ids=[],
                usage=None,
                cost_usd=None,
                cost_basis=None,
                duration_api_ms=None,
                wall_ms=0,
                cli_version=None,
                error=str(error),
            )
        self.replayed[request.key()] = recording
        return recording.result


class PacketSubsetSources:
    """Serves only the chosen packets' receipt entries, so a solicitation review sends just those packets to the
    provider. Every request is identical to the full review's, because a request depends on packet and solicitation
    alone."""

    def __init__(self, sources: EvalSources, packet_ids: list[str]) -> None:
        self.sources = sources
        self.packet_ids = set(packet_ids)

    def solicitation(self, solicitation_id: str) -> Solicitation:
        return self.sources.solicitation(solicitation_id)

    def receipt_log(self, solicitation_id: str) -> list[ReceiptEntry]:
        return [entry for entry in self.sources.receipt_log(solicitation_id) if entry.packet_id in self.packet_ids]

    def packet(self, packet_id: str) -> Packet:
        return self.sources.packet(packet_id)

    def license_registry(self) -> LicenseRegistry:
        return self.sources.license_registry()

    def surety_snapshots(self) -> list[SuretySnapshot]:
        return self.sources.surety_snapshots()

    def deployment_dir(self) -> Path:
        return self.sources.deployment_dir()


@dataclass
class SplitReview:
    worksheets: list[Worksheet]
    twin_reviews: list[PacketReview]
    recordings: list[Recording] = field(default_factory=list)
    missing_keys: set[str] = field(default_factory=set)


def _provider(entry: EvalConfig, sources: EvalSources, store: RecordingStore) -> Provider:
    if entry.provider == "regex-baseline":
        return RegexBaselineProvider()
    if entry.provider == "oracle":
        return OracleProvider(sources.labels_dir())
    return CountingReplayProvider(store)


def _review_split(entry: EvalConfig, split: Split, sources: EvalSources, store: RecordingStore) -> SplitReview:
    provider = _provider(entry, sources, store)
    config = entry.run_config()
    worksheets = [
        review_solicitation(solicitation_id, provider, config, sources)
        for solicitation_id in sources.split_solicitation_ids(split)
    ]
    twin_ids = sources.twin_packet_ids(split) if entry.include_twins else []
    twin_reviews = [review_packet(packet_id, provider, config, sources) for packet_id in twin_ids]
    return _with_recordings(SplitReview(worksheets=worksheets, twin_reviews=twin_reviews), provider)


def _review_subset(
    entry: EvalConfig, packet_ids: list[str], sources: EvalSources, store: RecordingStore
) -> SplitReview:
    subset = PacketSubsetSources(sources, packet_ids)
    provider = _provider(entry, sources, store)
    config = entry.run_config()
    solicitation_ids = sorted({sources.packet(packet_id).solicitation_id for packet_id in packet_ids})
    worksheets = [
        review_solicitation(solicitation_id, provider, config, subset) for solicitation_id in solicitation_ids
    ]
    return _with_recordings(SplitReview(worksheets=worksheets, twin_reviews=[]), provider)


def _with_recordings(review: SplitReview, provider: Provider) -> SplitReview:
    if isinstance(provider, CountingReplayProvider):
        review.recordings = [provider.replayed[key] for key in sorted(provider.replayed)]
        review.missing_keys = provider.missing_keys
    return review


def _run_config(entry: EvalConfig, sources: EvalSources, store: RecordingStore, labels: Labels) -> ConfigRun:
    if entry.packet_ids is not None:
        review = _review_subset(entry, entry.packet_ids, sources, store)
        return ConfigRun(
            entry=entry,
            recordings={entry.splits[0]: review.recordings},
            missing_keys=frozenset(review.missing_keys),
            repeat_operating=operating_metrics(review.worksheets, []),
            repeat_counts=operating_counts(review.worksheets, []),
        )
    reviews = {split: _review_split(entry, split, sources, store) for split in entry.splits}
    return ConfigRun(
        entry=entry,
        grades={
            split: grade(entry.config_id, split, review.worksheets, review.twin_reviews, labels, sources.packet)
            for split, review in reviews.items()
        },
        recordings={split: review.recordings for split, review in reviews.items()},
        missing_keys=frozenset(key for review in reviews.values() for key in review.missing_keys),
    )


def _guard(
    configs: dict[str, EvalConfig], sources: EvalSources, store: RecordingStore, labels: Labels
) -> tuple[Proportion | None, list[str]]:
    oracle = configs.get("C-oracle")
    if oracle is None:
        return None, []
    worksheets = {
        worksheet.solicitation_id: worksheet
        for split in oracle.splits
        for worksheet in _review_split(oracle, split, sources, store).worksheets
    }
    return grade_guard(worksheets, labels)


def _stability(
    configs: dict[str, EvalConfig], runs: dict[str, ConfigRun], sources: EvalSources, store: RecordingStore
) -> StabilityAgreement | None:
    """The three runs replay the same packet subset, so solicitation-level effects cannot differ between them."""
    entries = [configs.get(config_id) for config_id in STABILITY_CONFIG_IDS]
    repeat = entries[1]
    if repeat is None or repeat.packet_ids is None or any(entry is None for entry in entries):
        return None
    if any(runs[config_id].missing_recordings for config_id in STABILITY_CONFIG_IDS):
        return None
    packet_ids = repeat.packet_ids
    worksheet_runs = [
        _review_subset(entry, packet_ids, sources, store).worksheets for entry in entries if entry is not None
    ]
    return grade_stability(worksheet_runs, packet_ids)


def rulebook_digest(repo_root: Path, deployment_dir: Path) -> str:
    """Fingerprint of every file the rules read besides the packet, by repo-relative path and bytes: the deployment's
    rule, register and policy files, the solicitations and the receipt log. A solicitation's goal, license class or
    addendum flags change rule outcomes without changing any request key, so they are fingerprinted here."""
    data_dir = repo_root / "data"
    files = sorted(
        path
        for path in (
            *deployment_dir.rglob("*"),
            *(data_dir / "solicitations").glob("*.json"),
            data_dir / "receipt_log.json",
        )
        if path.is_file() and not path.name.startswith(".")
    )
    contents = [[path.relative_to(repo_root).as_posix(), sha256_hex(path.read_bytes())] for path in files]
    return sha256_hex(canonical_json(contents))


def _latest_null_probe(store: RecordingStore) -> Recording | None:
    successful = [recording for recording in store.iter_config(NULL_PROBE_CONFIG_ID) if recording.result.error is None]
    return max(successful, key=lambda recording: recording.recorded_at, default=None)


def run_eval(*, repo_root: Path, gate: bool, freeze_baseline: bool, check: bool = False) -> int:
    """Writes evals/results/results.json; returns 1 when freezing the baseline or a gate fails, or when one recordings
    directory mixes resolved models or CLI versions. With check it writes nothing: it returns 1 when the committed
    results.json differs byte for byte from what the recordings, labels, rules and configs produce now, and the gate
    reads the rebuilt results. The CLI refuses check with freeze_baseline, which writes."""
    config_file = load_eval_configs(repo_root)
    sources = open_sources(repo_root)
    store = RecordingStore(repo_root / RECORDINGS_PATH)
    labels = load_labels(repo_root)
    enabled = {entry.config_id: entry for entry in config_file.enabled()}
    runs = {config_id: _run_config(entry, sources, store, labels) for config_id, entry in enabled.items()}
    for run in runs.values():
        state = (
            f"not recorded ({run.missing_recordings} missing or stale recordings)" if run.missing_recordings else "ok"
        )
        print(f"{run.entry.config_id}: {state}")
    guard, failing_scenarios = _guard(enabled, sources, store, labels)
    results = build_results(
        EvaluationRun(
            configs=config_file,
            runs=list(runs.values()),
            guard=guard,
            failing_guard_scenarios=failing_scenarios,
            stability=_stability(enabled, runs, sources, store),
            null_probe=_latest_null_probe(store),
            labels_digest=labels_digest(labels),
            rulebook_digest=rulebook_digest(repo_root, sources.deployment_dir()),
        )
    )
    status = 0
    results_file = repo_root / RESULTS_PATH
    if not check:
        write_results(results, results_file)
        print(f"wrote {RESULTS_PATH}")
    elif not results_file.is_file() or results_file.read_bytes() != results_text(results).encode("utf-8"):
        print(f"{RESULTS_PATH} differs from what the recordings, labels, rules and configs produce; run bidesk eval")
        status = 1
    else:
        print(f"{RESULTS_PATH} matches what the recordings, labels, rules and configs produce")
    for directory in results.mixed_recording_directories():
        print(f"recordings directory {directory} mixes resolved models or CLI versions; re-record it from one model")
        status = 1
    if freeze_baseline:
        status |= baseline.freeze_baseline(results, repo_root)
    if gate:
        status |= baseline.run_gate(results, repo_root)
    return status
