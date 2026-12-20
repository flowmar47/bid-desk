"""Records one config's model calls through the claude CLI: resumable per recording key, capped by a run budget."""

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from bidesk.contracts.base import sha256_hex
from bidesk.contracts.evals import Split
from bidesk.contracts.provider import ExtractionRequest, Provider, ProviderName, ProviderResult
from bidesk.core.pipeline import review_packet
from bidesk.core.providers.claude_cli import ClaudeCLIProvider
from bidesk.core.providers.recording import RecordingStore
from bidesk.evals.configs import RECORDINGS_PATH, EvalConfig, covered_packet_ids, load_eval_configs, open_sources

NULL_PROBE_CONFIG_ID = "null-probe"
NULL_PROBE_SYSTEM_PROMPT = "Reply with the single word ok."
NULL_PROBE_USER_PROMPT = "Reply now."


class BudgetExceeded(Exception):
    pass


def make_cli_provider(max_budget_usd_per_call: float) -> Provider:
    return ClaudeCLIProvider(max_budget_usd_per_call=max_budget_usd_per_call)


class BudgetedRecordingProvider:
    """Saves every new result, reuses saved ones, and refuses new calls once this run's list-price spend reaches the
    budget. The refusal is sticky. Thread safe: counters are guarded, the call itself runs outside the lock."""

    def __init__(self, inner: Provider, store: RecordingStore, *, budget_usd: float, retry_failed: bool) -> None:
        self.inner = inner
        self.store = store
        self.budget_usd = budget_usd
        self.retry_failed = retry_failed
        self.name: ProviderName = inner.name
        self.new_calls = 0
        self.reused = 0
        self.failed = 0
        self.spent_usd = 0.0
        self.budget_exhausted = False
        self._lock = threading.Lock()

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        if self.store.exists(request):
            stored = self.store.load(request).result
            if stored.error is None or not self.retry_failed:
                with self._lock:
                    self.reused += 1
                    self.failed += stored.error is not None
                return stored
        with self._lock:
            # shortcut: calls already in flight are not reserved against the budget, so a run can overshoot it by up
            # to concurrency x the per-call cap; reserve each call's cap here if the ceiling must be strict.
            if self.budget_exhausted or self.spent_usd >= self.budget_usd:
                self.budget_exhausted = True
                raise BudgetExceeded(f"run budget ${self.budget_usd:.2f} reached (spent ${self.spent_usd:.4f})")
            self.new_calls += 1
        result = self.inner.extract(request)
        self.store.save(request, result)
        with self._lock:
            self.spent_usd += result.cost_usd or 0.0
            self.failed += result.error is not None
        return result


def _refusal(entry: EvalConfig) -> str | None:
    if entry.provider != "claude-cli":
        return f"{entry.config_id} uses the {entry.provider} provider and makes no model calls; nothing to record"
    if entry.replays_only():
        return (
            f"{entry.config_id} is simulated from {entry.recording_config_id}'s recordings and makes no new calls; "
            f"record {entry.recording_config_id} instead"
        )
    return None


def record_command(
    *,
    repo_root: Path,
    config_id: str,
    split: str | None,
    limit: int | None,
    budget_usd: float,
    concurrency: int,
    retry_failed: bool,
) -> int:
    """Exit 0 when every packet finished, 1 when the budget stopped the run, 2 on a usage error."""
    configs = load_eval_configs(repo_root)
    entry = configs.find(config_id)
    if entry is None:
        known = ", ".join(candidate.config_id for candidate in configs.configs)
        print(f"unknown config {config_id}; configured: {known}")
        return 2
    refusal = _refusal(entry)
    if refusal is not None:
        print(refusal)
        return 2
    if concurrency < 1:
        print("concurrency must be at least 1")
        return 2
    splits: list[Split] = list(entry.splits)
    if split is not None:
        chosen = next((candidate for candidate in entry.splits if candidate == split), None)
        if chosen is None:
            print(f"{entry.config_id} covers {', '.join(entry.splits)}, not {split}")
            return 2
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
        retry_failed=retry_failed,
    )
    unfinished = 0
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(review_packet, packet_id, provider, run_config, sources) for packet_id in packet_ids]
        for future in as_completed(futures):
            try:
                future.result()
            except BudgetExceeded:
                unfinished += 1

    print(
        f"{entry.config_id} ({', '.join(splits)}, {len(packet_ids)} packets): new calls {provider.new_calls}, "
        f"reused {provider.reused}, failed {provider.failed}; list-price estimate ${provider.spent_usd:.4f} "
        f"of ${budget_usd:.2f} budget"
    )
    if provider.failed:
        print("results with an error stay recorded; rerun with --retry-failed to call those requests again")
    if provider.budget_exhausted:
        print(f"budget reached: {unfinished} packet(s) not finished; rerun to resume from the saved recordings")
        return 1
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
    """One trivial call on the recommended config's tier, so the report can disclose the CLI's fixed token overhead."""
    configs = load_eval_configs(repo_root)
    entry = configs.find(configs.recommended_config_id)
    if entry is None or entry.provider != "claude-cli":
        print(f"recommended config {configs.recommended_config_id} makes no model calls; nothing to probe")
        return 2
    request = null_probe_request(entry.model_alias)
    result = make_cli_provider(entry.max_budget_usd_per_call).extract(request)
    path = RecordingStore(repo_root / RECORDINGS_PATH).save(request, result)
    if result.error is not None or result.usage is None:
        print(f"null probe failed: {result.error or 'no usage reported'}; saved {path}")
        return 1
    usage = result.usage
    print(
        f"null probe ({entry.model_alias}; resolved model ids {', '.join(result.resolved_model_ids) or 'none'}): "
        f"input {usage.input_tokens}, cache creation {usage.cache_creation_input_tokens}, "
        f"cache read {usage.cache_read_input_tokens} tokens; saved {path}"
    )
    return 0
