"""Records one config's model calls through the claude CLI: resumable per recording key, capped by a run budget."""

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from bidesk.contracts.base import sha256_hex
from bidesk.contracts.evals import Split
from bidesk.contracts.provider import ExtractionRequest, Provider, ProviderName, ProviderResult, ProviderUnavailable
from bidesk.core.pipeline import review_packet
from bidesk.core.providers.claude_cli import RATE_LIMITED_STATUS, ClaudeCLIProvider
from bidesk.core.providers.recording import RecordingStore
from bidesk.evals.configs import RECORDINGS_PATH, EvalConfig, covered_packet_ids, load_eval_configs, open_sources

NULL_PROBE_CONFIG_ID = "null-probe"
NULL_PROBE_SYSTEM_PROMPT = "Reply with the single word ok."
NULL_PROBE_USER_PROMPT = "Reply now."

EXIT_BUDGET_REACHED = 1
EXIT_PROBE_FAILED = 1
EXIT_USAGE_ERROR = 2
EXIT_PROVIDER_UNAVAILABLE = 3
EXIT_STOPPED_BY_ERROR = 4


class CallRefused(Exception):
    """A new call was refused: the run budget is spent, or the run has stopped."""


class MixedRecordings(Exception):
    """A new result names a resolved model or CLI version that differs from the config's saved recordings."""


@dataclass
class RecordedIdentity:
    model_ids: set[tuple[str, ...]]
    cli_versions: set[str | None]

    def describe(self) -> str:
        model_ids = sorted(", ".join(ids) for ids in self.model_ids)
        return f"{model_ids} on {sorted(str(version) for version in self.cli_versions)}"


def recorded_identity(store: RecordingStore, config_id: str) -> RecordedIdentity:
    """The sorted resolved-model-id tuples (results that report none are ignored) and CLI versions of a config's
    saved recordings."""
    saved = [recording.result for recording in store.iter_config(config_id)]
    return RecordedIdentity(
        model_ids={tuple(sorted(stored.resolved_model_ids)) for stored in saved if stored.resolved_model_ids},
        cli_versions={stored.cli_version for stored in saved},
    )


def _unsaved_outcome(result: ProviderResult) -> str | None:
    """Outcomes a recording run never saves; each stops the run as a call that could not reach the model does."""
    if result.error is not None and result.raw.get("api_error_status") == RATE_LIMITED_STATUS:
        return (
            f"rate limited (HTTP {RATE_LIMITED_STATUS}): throttling measures the account, not the model; wait for the "
            f"limit to reset"
        )
    if result.cli_version is None:
        return "the call reports no CLI version, and an unreadable version is never a recording identity"
    return None


def make_cli_provider(max_budget_usd_per_call: float) -> Provider:
    return ClaudeCLIProvider(max_budget_usd_per_call=max_budget_usd_per_call)


class BudgetedRecordingProvider:
    """Saves every model outcome, reuses saved ones, and refuses new calls once this run's list-price spend reaches the
    budget or the run stops. A call of unknown cost is charged the per-call cap. A rate limit or a result without a CLI
    version is not saved and stops the run as ProviderUnavailable. A result whose resolved model or CLI version
    differs from the config's saved recordings is not saved. Thread safe: counters are guarded, the call itself runs
    outside the lock."""

    def __init__(
        self, inner: Provider, store: RecordingStore, *, budget_usd: float, max_budget_usd_per_call: float
    ) -> None:
        self.inner = inner
        self.store = store
        self.budget_usd = budget_usd
        self.max_budget_usd_per_call = max_budget_usd_per_call
        self.name: ProviderName = inner.name
        self.new_calls = 0
        self.reused = 0
        self.failed = 0
        self.unknown_cost_calls = 0
        self.spent_usd = 0.0
        self.budget_exhausted = False
        self.stop_reason: str | None = None
        self._identities: dict[str, RecordedIdentity] = {}
        self._lock = threading.Lock()

    def stop(self, reason: str) -> None:
        """Sticky: every later new call is refused. The first reason is kept."""
        with self._lock:
            self.stop_reason = self.stop_reason or reason

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        if self.store.exists(request):
            stored = self.store.load(request).result
            with self._lock:
                self.reused += 1
                self.failed += stored.error is not None
            return stored
        with self._lock:
            if self.stop_reason is not None:
                raise CallRefused(f"not called: {self.stop_reason}")
            # shortcut: calls already in flight are not reserved against the budget, so a run can overshoot it by up
            # to concurrency x the per-call cap; reserve each call's cap here if the ceiling must be strict.
            if self.spent_usd >= self.budget_usd:
                self.budget_exhausted = True
                self.stop_reason = f"run budget ${self.budget_usd:.2f} reached (spent ${self.spent_usd:.4f})"
                raise CallRefused(self.stop_reason)
            self.new_calls += 1
        try:
            result = self.inner.extract(request)
        except ProviderUnavailable as error:
            with self._lock:
                self._charge(None)
                self.stop_reason = self.stop_reason or f"a call could not reach the model ({error})"
            raise
        with self._lock:
            self._charge(result.cost_usd)
            unsaved = _unsaved_outcome(result)
            if unsaved is not None:
                self.stop_reason = self.stop_reason or unsaved
                raise ProviderUnavailable(unsaved)
            self.failed += result.error is not None
            conflict = self._identity_conflict(request.config_id, result)
            if conflict is not None:
                self.stop_reason = self.stop_reason or conflict
                raise MixedRecordings(conflict)
        self.store.save(request, result)
        return result

    def _charge(self, cost_usd: float | None) -> None:
        self.spent_usd += self.max_budget_usd_per_call if cost_usd is None else cost_usd
        self.unknown_cost_calls += cost_usd is None

    def _identity_conflict(self, config_id: str, result: ProviderResult) -> str | None:
        """Called under the lock. An accepted result's identity is kept at once, so concurrent first saves agree."""
        known = self._identities.get(config_id)
        if known is None:
            known = recorded_identity(self.store, config_id)
            self._identities[config_id] = known
        model_ids = tuple(sorted(result.resolved_model_ids))
        # A timeout reports no model ids; it is still checked for the CLI version.
        candidate_model_ids = known.model_ids | {model_ids} if model_ids else known.model_ids
        candidate_versions = known.cli_versions | {result.cli_version}
        if len(candidate_model_ids) > 1 or len(candidate_versions) > 1:
            return (
                f"{config_id}: this call resolved [{', '.join(model_ids)}] on CLI {result.cli_version}, but the saved "
                f"recordings name {known.describe()}; not saved. Record into a fresh config or re-record the config"
            )
        known.model_ids = candidate_model_ids
        known.cli_versions = candidate_versions
        return None


def _refusal(entry: EvalConfig) -> str | None:
    if entry.provider != "claude-cli":
        return f"{entry.config_id} uses the {entry.provider} provider and makes no model calls; nothing to record"
    if entry.replays_only():
        return (
            f"{entry.config_id} is simulated from {entry.recording_config_id}'s recordings and makes no new calls; "
            f"record {entry.recording_config_id} instead"
        )
    return None


def _print_summary(entry: EvalConfig, splits: list[Split], packets: int, provider: BudgetedRecordingProvider) -> None:
    unknown_cost = (
        f" ({provider.unknown_cost_calls} call(s) of unknown cost counted at the "
        f"${provider.max_budget_usd_per_call:g} per-call cap)"
        if provider.unknown_cost_calls
        else ""
    )
    print(
        f"{entry.config_id} ({', '.join(splits)}, {packets} packets): new calls {provider.new_calls}, "
        f"reused {provider.reused}, failed {provider.failed}; list-price estimate ${provider.spent_usd:.4f} "
        f"of ${provider.budget_usd:.2f} budget{unknown_cost}"
    )
    if provider.failed:
        print("model failures stay recorded and count against the config; they are results, not retries")


def record_command(
    *,
    repo_root: Path,
    config_id: str,
    split: str | None,
    limit: int | None,
    budget_usd: float,
    concurrency: int,
) -> int:
    """Exit 0 when every packet finished, 1 when the budget stopped the run, 2 on a usage error, 3 when a call could
    not reach the model, was rate limited or had no readable CLI version, 4 when any other error stopped the run. The
    spend summary is always printed."""
    configs = load_eval_configs(repo_root)
    entry = configs.find(config_id)
    if entry is None:
        known = ", ".join(candidate.config_id for candidate in configs.configs)
        print(f"unknown config {config_id}; configured: {known}")
        return EXIT_USAGE_ERROR
    refusal = _refusal(entry)
    if refusal is not None:
        print(refusal)
        return EXIT_USAGE_ERROR
    if concurrency < 1:
        print("concurrency must be at least 1")
        return EXIT_USAGE_ERROR
    splits: list[Split] = list(entry.splits)
    if split is not None:
        chosen = next((candidate for candidate in entry.splits if candidate == split), None)
        if chosen is None:
            print(f"{entry.config_id} covers {', '.join(entry.splits)}, not {split}")
            return EXIT_USAGE_ERROR
        splits = [chosen]

    sources = open_sources(repo_root)
    packet_ids = covered_packet_ids(entry, sources, splits)
    if limit is not None:
        packet_ids = packet_ids[:limit]
    run_config = entry.run_config()
    provider = BudgetedRecordingProvider(
        make_cli_provider(run_config.max_budget_usd_per_call),
        RecordingStore(repo_root / RECORDINGS_PATH),
        budget_usd=budget_usd,
        max_budget_usd_per_call=run_config.max_budget_usd_per_call,
    )
    unfinished = 0
    unavailable: str | None = None
    stopped_by: str | None = None
    try:
        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [
                executor.submit(review_packet, packet_id, provider, run_config, sources) for packet_id in packet_ids
            ]
            try:
                for future in as_completed(futures):
                    try:
                        future.result()
                    except CallRefused:
                        unfinished += 1
                    except ProviderUnavailable as error:
                        unfinished += 1
                        unavailable = unavailable or str(error)
                    except Exception as error:
                        unfinished += 1
                        stopped_by = stopped_by or f"{type(error).__name__}: {error}"
                        provider.stop(stopped_by)
            finally:
                # Leaving the executor waits for every queued packet; once the loop ends, for any reason, none of
                # them may start a new paid call.
                provider.stop("the run stopped")
    finally:
        _print_summary(entry, splits, len(packet_ids), provider)
    if stopped_by is not None:
        print(f"stopped by an error: {stopped_by}; {unfinished} packet(s) not finished")
        return EXIT_STOPPED_BY_ERROR
    if unavailable is not None:
        print(
            f"stopped: {unavailable}; nothing was recorded for that call and {unfinished} packet(s) are not finished; "
            f"fix it and rerun to resume"
        )
        return EXIT_PROVIDER_UNAVAILABLE
    if provider.budget_exhausted:
        print(f"budget reached: {unfinished} packet(s) not finished; rerun to resume from the saved recordings")
        return EXIT_BUDGET_REACHED
    return 0


def null_probe_request(model_alias: str) -> ExtractionRequest:
    return ExtractionRequest(
        config_id=NULL_PROBE_CONFIG_ID,
        provider="claude-cli",
        model_alias=model_alias,
        prompt_version=NULL_PROBE_CONFIG_ID,
        system_prompt=NULL_PROBE_SYSTEM_PROMPT,
        user_prompt=NULL_PROBE_USER_PROMPT,
        json_schema=None,
        packet_id=NULL_PROBE_CONFIG_ID,
        packet_sha256=sha256_hex(NULL_PROBE_USER_PROMPT),
    )


def null_probe_command(*, repo_root: Path) -> int:
    """One trivial call on the recommended config's tier, so the report can disclose the CLI's fixed token overhead.
    Only a successful probe on the CLI version and resolved model ids of the recommended config's recordings is saved,
    so a failed or mismatched one never replaces the last good probe."""
    configs = load_eval_configs(repo_root)
    entry = configs.find(configs.recommended_config_id)
    if entry is None or entry.provider != "claude-cli":
        print(f"recommended config {configs.recommended_config_id} makes no model calls; nothing to probe")
        return EXIT_USAGE_ERROR
    store = RecordingStore(repo_root / RECORDINGS_PATH)
    recordings_config_id = entry.run_config().recordings_config_id()
    recorded = recorded_identity(store, recordings_config_id)
    if not recorded.cli_versions:
        print(f"{recordings_config_id} has no recordings for the probe to match; record {recordings_config_id} first")
        return EXIT_USAGE_ERROR
    request = null_probe_request(entry.model_alias)
    try:
        result = make_cli_provider(entry.max_budget_usd_per_call).extract(request)
    except ProviderUnavailable as error:
        print(f"null probe could not reach the model: {error}; nothing saved")
        return EXIT_PROVIDER_UNAVAILABLE
    if result.error is not None or result.usage is None:
        print(f"null probe failed: {result.error or 'no usage reported'}; not saved, the last good probe stays")
        return EXIT_PROBE_FAILED
    probe = RecordedIdentity(model_ids={tuple(sorted(result.resolved_model_ids))}, cli_versions={result.cli_version})
    if probe != recorded:
        print(
            f"null probe resolved {probe.describe()}, but {recordings_config_id}'s recordings name "
            f"{recorded.describe()}; not saved, the last good probe stays"
        )
        return EXIT_PROBE_FAILED
    path = store.save(request, result)
    usage = result.usage
    print(
        f"null probe ({entry.model_alias}; resolved model ids {', '.join(result.resolved_model_ids)}; "
        f"CLI {result.cli_version}): input {usage.input_tokens}, cache creation {usage.cache_creation_input_tokens}, "
        f"cache read {usage.cache_read_input_tokens} tokens; saved {path}"
    )
    return 0
