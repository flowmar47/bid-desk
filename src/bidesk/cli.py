"""bidesk command line (FICTIONAL reference engagement): review, decide, demo, serve and mcp, plus thin delegations
to the eval harness (eval, record, probe, report)."""

import argparse
import sys
import time
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import yaml
from fastapi import FastAPI
from mcp.server.mcpserver import MCPServer
from pydantic import JsonValue, TypeAdapter

from bidesk.contracts.base import Contract, canonical_json
from bidesk.contracts.labels import ScenarioDecision
from bidesk.contracts.provider import EscalationConfig, Provider, RunConfig, Sources, StaleRecording
from bidesk.contracts.results import (
    Decision,
    DecisionInput,
    Finding,
    GuardResult,
    Proposal,
    StaleWorksheet,
    Worksheet,
    finding_id,
)
from bidesk.contracts.rules import EffectiveDateEntry, Rulebook
from bidesk.core.decisions import (
    WORKSHEET_PROPOSER,
    DecisionLog,
    DecisionLogCorrupt,
    InvalidDecision,
    current_decisions,
)
from bidesk.core.guard import guard
from bidesk.core.memo import draft_memo, recommended_row
from bidesk.core.parsers import format_cents
from bidesk.core.pipeline import SOLICITATION_ID_PATTERN, SolicitationMismatch, is_solicitation_id, review_solicitation
from bidesk.core.providers import OracleProvider, RecordingStore, ReplayProvider
from bidesk.core.providers.regex_baseline import RegexBaselineProvider
from bidesk.core.rulebook import load_rulebook
from bidesk.core.sources import FileSources
from bidesk.core.worksheet_html import render_worksheet_html
from bidesk.mcp_server.server import create_mcp_server, serve_stdio
from bidesk.service.app import AwardRecommendation, ServiceDependencies, create_app
from bidesk.service.outbox import AWARD_ROUTE, REPLAYED_HEADER, Outbox, idempotency_key
from bidesk.service.portal_client import HttpLicenseRegistry, PortalSources
from bidesk.service.proposals import ProposalError, ProposalStore
from bidesk.service.store import WorksheetStore
from bidesk_mocks.erp import ErpStore, create_erp_app
from bidesk_mocks.faults import ERP_AWARD, Fault, FaultPlan
from bidesk_mocks.licenses import OutageSwitch, create_license_app
from bidesk_mocks.portal import create_portal_app
from bidesk_mocks.transport import in_process_client

PROJECT_NAME = "bid-desk"
STATE_DATABASE = "bidesk.sqlite3"
CONFIGS_FILE = Path("evals") / "configs.yaml"
RECORDINGS_DIR = Path("evals") / "recordings"
RESULTS_FILE = Path("evals") / "results" / "results.json"
RECOMMENDED = "recommended"
ORACLE_CONFIG_ID = "C-oracle"
DEMO_DIRECTORY = "demo"
NO_RECORDINGS_NOTICE = "no recordings yet; showing the oracle path"
BANNER = "FICTIONAL reference engagement: the City of Quillfield, its bidders and its rules are invented."
ESCALATE_TO_C3 = EscalationConfig(config_id="C3", model_alias="sonnet", prompt_version="v2")
# Mirrors spec section 8; evals/configs.yaml, when present, is the source of truth instead.
DEFAULT_CONFIGS = [
    RunConfig(config_id="C0", provider="regex-baseline", model_alias="none", prompt_version="v2"),
    RunConfig(config_id=ORACLE_CONFIG_ID, provider="oracle", model_alias="none", prompt_version="v2"),
    RunConfig(config_id="C1", provider="claude-cli", model_alias="haiku", prompt_version="v1"),
    RunConfig(config_id="C2", provider="claude-cli", model_alias="haiku", prompt_version="v2"),
    RunConfig(config_id="C3", provider="claude-cli", model_alias="sonnet", prompt_version="v2"),
    RunConfig(
        config_id="C4",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version="v2",
        recording_config_id="C2",
        escalation=ESCALATE_TO_C3,
    ),
    RunConfig(
        config_id="A1",
        provider="claude-cli",
        model_alias="haiku",
        prompt_version="v2",
        recording_config_id="C2",
        verifier_enabled=False,
    ),
]
JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class UsageError(Exception):
    """A mistake in the command line or its input files; reported without a traceback."""


class DecisionFile(Contract):
    decisions: list[ScenarioDecision]


class ErpScenario(Contract):
    client_timeout_seconds: float
    faults: list[Fault]


class DemoScenario(Contract):
    solicitation_id: str
    officer_id: str
    config_fallback_order: list[str]
    inconsistent_decisions: str
    fixed_decisions: str
    erp: ErpScenario


@dataclass(frozen=True)
class Workspace:
    root: Path
    out: Path

    def sources(self) -> FileSources:
        return FileSources(self.root)

    def state_database(self) -> Path:
        self.out.mkdir(parents=True, exist_ok=True)
        return self.out / STATE_DATABASE

    def solicitation_dir(self, solicitation_id: str) -> Path:
        directory = self.out / solicitation_id
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def decision_log(self, solicitation_id: str) -> DecisionLog:
        return DecisionLog(self.solicitation_dir(solicitation_id) / "decisions.jsonl")

    def worksheets(self) -> WorksheetStore:
        return WorksheetStore(self.state_database())


def find_repo_root(start: Path) -> Path:
    for directory in (start, *start.parents):
        pyproject = directory / "pyproject.toml"
        if pyproject.is_file() and tomllib.loads(pyproject.read_text()).get("project", {}).get("name") == PROJECT_NAME:
            return directory
    raise UsageError(f"no {PROJECT_NAME} pyproject.toml above {start}; pass --root")


def load_run_configs(root: Path) -> list[RunConfig]:
    if not (root / CONFIGS_FILE).is_file():
        return DEFAULT_CONFIGS
    from bidesk.evals.configs import load_eval_configs

    return [entry.run_config() for entry in load_eval_configs(root).configs]


def find_config(root: Path, config_id: str) -> RunConfig:
    """Case-insensitive, so `--config c2` finds C2."""
    configs = load_run_configs(root)
    match = next((config for config in configs if config.config_id.lower() == config_id.lower()), None)
    if match is None:
        raise UsageError(f"unknown config {config_id}; known: {', '.join(config.config_id for config in configs)}")
    return match


def provider_for(config: RunConfig, root: Path, sources: FileSources) -> Provider:
    if config.provider == "oracle":
        return OracleProvider(sources.labels_dir())
    if config.provider == "regex-baseline":
        return RegexBaselineProvider()
    return ReplayProvider(RecordingStore(root / RECORDINGS_DIR))


def review_inputs_present(config: RunConfig, root: Path) -> bool:
    """What the config reviews from is on disk: its recordings, or the gold labels for the oracle."""
    # shortcut: checks that each recordings directory holds any file, not that it covers a given solicitation; a
    # review of an unrecorded solicitation still stops with StaleRecording. Index recordings by solicitation to
    # refuse earlier.
    if config.provider == "regex-baseline":
        return True
    if config.provider == "oracle":
        return FileSources(root).labels_dir().is_dir()
    needed = [config.recordings_config_id()] + ([config.escalation.config_id] if config.escalation else [])
    return all(any((root / RECORDINGS_DIR / config_id).glob("*.json")) for config_id in needed)


def recommended_config_id(root: Path) -> str | None:
    """The recommendation evals/configs.yaml declares (results.json repeats it); None without that file."""
    if not (root / CONFIGS_FILE).is_file():
        return None
    from bidesk.evals.configs import load_eval_configs

    return load_eval_configs(root).recommended_config_id


def service_config(root: Path, requested: str | None) -> RunConfig:
    """The --config asked for, else the recommended config. serve never falls back to the oracle on its own,
    because the oracle reads the gold labels and its worksheets are correct by construction."""
    if requested is None:
        recommended = recommended_config_id(root)
        if recommended is None:
            raise UsageError(f"no recommended config: {CONFIGS_FILE} is missing; pass --config")
        requested = recommended
    config = find_config(root, requested)
    if not review_inputs_present(config, root):
        source = "the gold labels" if config.provider == "oracle" else f"recordings under {RECORDINGS_DIR}"
        raise UsageError(f"{config.config_id} cannot serve reviews: {source} are missing; pass another --config")
    return config


def load_decisions(path: Path) -> list[ScenarioDecision]:
    if not path.is_file():
        raise UsageError(f"no decision file {path}")
    return DecisionFile.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))).decisions


def decision_inputs(worksheet: Worksheet, decisions: list[ScenarioDecision], officer_id: str) -> list[DecisionInput]:
    """Decisions name findings by (packet, rule, reason code, subject); each must exist on this worksheet."""
    known = {finding.finding_id for finding in worksheet.findings}
    inputs = []
    for decision in decisions:
        target = finding_id(decision.packet_id, decision.rule_id, decision.reason_code, decision.subject)
        if target not in known:
            raise UsageError(f"no finding {target} on worksheet {worksheet.worksheet_hash[:12]}")
        inputs.append(
            DecisionInput(
                finding_id=target,
                worksheet_hash=worksheet.worksheet_hash,
                action=decision.action,
                clause_id=decision.clause_id,
                reason=decision.reason,
                distinguishing_reason=decision.distinguishing_reason,
                officer_id=officer_id,
                proposer_id=WORKSHEET_PROPOSER,
            )
        )
    return inputs


def guard_state(worksheet: Worksheet, log: DecisionLog) -> tuple[list[Decision], GuardResult]:
    current = list(current_decisions(worksheet, log.entries()).values())
    return current, guard(worksheet, current)


def describe_guard(result: GuardResult) -> list[str]:
    if result.clear:
        return ["guard CLEAR: every finding is decided and like findings are treated alike"]
    lines = [f"guard BLOCKED: {len(result.violations)} violation(s), {len(result.undecided_finding_ids)} undecided"]
    lines += [f"  {violation.group_key}: {violation.message}" for violation in result.violations]
    lines += [f"  FAILED_MODEL packet needs manual review: {packet_id}" for packet_id in result.failed_packet_ids]
    return lines


def write_worksheet(workspace: Workspace, worksheet: Worksheet) -> Path:
    """Stores the worksheet for decide, serve and mcp, and writes worksheet.json and worksheet.html."""
    workspace.worksheets().save(worksheet)
    directory = workspace.solicitation_dir(worksheet.solicitation_id)
    (directory / "worksheet.json").write_text(worksheet.model_dump_json(indent=2), encoding="utf-8")
    current, guard_result = guard_state(worksheet, workspace.decision_log(worksheet.solicitation_id))
    html_path = directory / "worksheet.html"
    html_path.write_text(render_worksheet_html(worksheet, current, guard_result), encoding="utf-8")
    return html_path


def rulebook_for(sources: Sources, solicitation_id: str) -> Rulebook:
    return load_rulebook(sources.deployment_dir(), sources.solicitation(solicitation_id).bid_opening.date())


def stored_worksheet(workspace: Workspace, solicitation_id: str) -> Worksheet:
    worksheet = workspace.worksheets().get(solicitation_id)
    if worksheet is None:
        raise UsageError(f"{solicitation_id} has not been reviewed; run `bidesk review {solicitation_id}` first")
    return worksheet


def solicitation_id_argument(value: str) -> str:
    if not is_solicitation_id(value):
        raise argparse.ArgumentTypeError(f"{value!r} does not match {SOLICITATION_ID_PATTERN}")
    return value


def worksheet_with_hash(workspace: Workspace, worksheet_hash: str) -> Worksheet | None:
    store = workspace.worksheets()
    sheets = [sheet for sheet_id in store.solicitation_ids() if (sheet := store.get(sheet_id)) is not None]
    return next((sheet for sheet in sheets if sheet.worksheet_hash == worksheet_hash), None)


def proposal_lines(proposal: Proposal, worksheet: Worksheet | None) -> list[str]:
    """Every field the assistant wrote, quoted with repr so an embedded line break cannot forge another line."""
    finding = (
        next((item for item in worksheet.findings if item.finding_id == proposal.finding_id), None)
        if worksheet
        else None
    )
    outcome = f"{finding.result.outcome} under {finding.result.clause_id}" if finding else "worksheet no longer current"
    return [
        f"proposal {proposal.proposal_id} ({proposal.status}) on worksheet {proposal.worksheet_hash[:12]}",
        f"  finding: {proposal.finding_id!r}",
        f"  outcome: {outcome}",
        f"  action: {proposal.action}",
        f"  clause: {proposal.clause_id!r}",
        f"  reason: {proposal.reason!r}",
        f"  distinguishing_reason: {proposal.distinguishing_reason!r}",
        f"  proposer: {proposal.proposer_id!r}",
    ]


def command_review(workspace: Workspace, arguments: argparse.Namespace) -> int:
    config = find_config(workspace.root, arguments.config)
    sources = workspace.sources()
    worksheet = review_solicitation(
        arguments.solicitation_id, provider_for(config, workspace.root, sources), config, sources
    )
    html_path = write_worksheet(workspace, worksheet)
    print(f"{worksheet.solicitation_id} reviewed with {config.config_id}: {len(worksheet.findings)} findings")
    print(f"wrote {html_path.parent / 'worksheet.json'} and {html_path}")
    return 0


def command_decide(workspace: Workspace, arguments: argparse.Namespace) -> int:
    if arguments.accept:
        proposals = ProposalStore(workspace.state_database())
        proposal = proposals.get(arguments.accept)
        worksheet = worksheet_with_hash(workspace, proposal.worksheet_hash)
        print("\n".join(proposal_lines(proposal, worksheet)))
        if worksheet is None:
            raise UsageError(f"proposal {proposal.proposal_id} was made against a worksheet that is no longer stored")
        if not arguments.yes:
            raise UsageError(
                f"not recorded; after reading the proposal above, add --yes to accept it as {arguments.officer}"
            )
        decision = proposals.accept(
            proposal.proposal_id, arguments.officer, worksheet, workspace.decision_log(worksheet.solicitation_id)
        )
        print(f"accepted {proposal.proposal_id}: {decision.action} {decision.finding_id} by {decision.officer_id}")
        return 0
    if arguments.solicitation_id is None or arguments.file is None:
        raise UsageError("decide needs <solicitation_id> --file <decisions.yaml>, or --accept <proposal_id>")
    worksheet = stored_worksheet(workspace, arguments.solicitation_id)
    log = workspace.decision_log(worksheet.solicitation_id)
    inputs = decision_inputs(worksheet, load_decisions(Path(arguments.file)), arguments.officer)
    for decision_input in inputs:
        log.append(worksheet, decision_input)
    print(f"recorded {len(inputs)} decision(s) in {log.path}")
    print("\n".join(describe_guard(guard_state(worksheet, log)[1])))
    return 0


def command_proposals(workspace: Workspace, arguments: argparse.Namespace) -> int:
    pending = ProposalStore(workspace.state_database()).pending(arguments.solicitation_id)
    for proposal in pending:
        print("\n".join(proposal_lines(proposal, worksheet_with_hash(workspace, proposal.worksheet_hash))))
    print(f"{len(pending)} pending proposal(s); accept one with `bidesk decide --accept <id> --officer <id> --yes`")
    return 0


def build_service_app(workspace: Workspace, config: RunConfig) -> FastAPI:
    sources = workspace.sources()
    provider = provider_for(config, workspace.root, sources)
    database = workspace.state_database()
    return create_app(
        ServiceDependencies(
            review=lambda solicitation_id: review_solicitation(solicitation_id, provider, config, sources),
            decision_log=workspace.decision_log,
            current_decisions=current_decisions,
            guard=guard,
            draft_memo=lambda worksheet, decisions, signoff: draft_memo(
                worksheet, decisions, signoff=signoff, rulebook=rulebook_for(sources, worksheet.solicitation_id)
            ),
            worksheets=WorksheetStore(database),
            outbox=Outbox(database),
            # shortcut: the ERP is the in-process mock; point an httpx.Client at the real ERP base URL to deploy.
            erp_client=in_process_client(create_erp_app(ErpStore()), base_url="http://erp"),
            render_worksheet_html=render_worksheet_html,
            rejected_decision_errors=(InvalidDecision,),
            conflicting_decision_errors=(StaleWorksheet, DecisionLogCorrupt),
            refused_review_errors=(SolicitationMismatch, StaleRecording),
        )
    )


def build_mcp_server(workspace: Workspace) -> MCPServer:
    sources = workspace.sources()
    entries = TypeAdapter(list[EffectiveDateEntry]).validate_python(
        yaml.safe_load((sources.deployment_dir() / "rules" / "effective_dates.yaml").read_text(encoding="utf-8"))
    )
    rulebooks = [load_rulebook(sources.deployment_dir(), entry.effective_from) for entry in entries]
    database = workspace.state_database()
    return create_mcp_server(WorksheetStore(database), ProposalStore(database), sources.packet, rulebooks)


def command_serve(workspace: Workspace, arguments: argparse.Namespace) -> int:
    import uvicorn

    config = service_config(workspace.root, arguments.config)
    print(f"serving the review service with {config.config_id} on http://{arguments.host}:{arguments.port}")
    uvicorn.run(build_service_app(workspace, config), host=arguments.host, port=arguments.port)
    return 0


def command_mcp(workspace: Workspace, arguments: argparse.Namespace) -> int:
    serve_stdio(build_mcp_server(workspace))
    return 0


def cited_text(finding: Finding) -> str:
    """The first evidence line as `pNN LNN "quote"`, or the explanation when the finding cites nothing."""
    if not finding.result.evidence:
        return finding.result.explanation
    citation = finding.result.evidence[0]
    return f'p{citation.page:02d} L{citation.line_start:02d} "{citation.quote}"'


def finding_label(finding: Finding) -> str:
    subject = f" {finding.result.subject}" if finding.result.subject else ""
    return f"{finding.packet_id} {finding.bidder_id} {finding.result.rule_id} {finding.result.reason_code}{subject}"


def tabulation_lines(worksheet: Worksheet) -> list[str]:
    def cell(rank: int | None, bidder_id: str, total_cents: int | None) -> str:
        amount = format_cents(total_cents) if total_cents is not None else "not ranked"
        return f"{rank or '-':>2} {bidder_id:<7} {amount:>15}"

    lines = [f"   {'AS READ':<27}   {'CORRECTED':<27}   STATUS"]
    for as_read, corrected in zip(worksheet.as_read.rows, worksheet.corrected.rows, strict=True):
        lines.append(
            f"   {cell(as_read.rank, as_read.bidder_id, as_read.total_cents)}   "
            f"{cell(corrected.rank, corrected.bidder_id, corrected.total_cents)}   {corrected.responsive_status}"
        )
    return lines


def rank_movements(worksheet: Worksheet) -> list[str]:
    corrected = {row.bidder_id: row.rank for row in worksheet.corrected.rows}
    return [
        f"   {row.bidder_id} {row.bidder_name}: as-read rank {row.rank}, corrected rank {corrected[row.bidder_id]}"
        for row in worksheet.as_read.rows
        if row.rank is not None and corrected.get(row.bidder_id) not in (None, row.rank)
    ]


def demo_review(
    workspace: Workspace, scenario: DemoScenario, portal_sources: PortalSources, forced_config: str | None
) -> tuple[Worksheet, RunConfig]:
    """Walks the scenario's fallback order. A config without recordings, or whose recordings do not cover the
    packets, falls through to the next one."""
    order = [forced_config] if forced_config else scenario.config_fallback_order
    for candidate in order:
        config_id = recommended_config_id(workspace.root) if candidate == RECOMMENDED else candidate
        config = find_config(workspace.root, config_id) if config_id is not None else None
        if config is None or not review_inputs_present(config, workspace.root):
            print(f"   {NO_RECORDINGS_NOTICE}" if candidate == RECOMMENDED else f"   no recordings for {candidate}")
            continue
        try:
            provider = provider_for(config, workspace.root, workspace.sources())
            return review_solicitation(scenario.solicitation_id, provider, config, portal_sources), config
        except StaleRecording as error:
            print(f"   {config.config_id} recordings do not cover {scenario.solicitation_id}: {error}")
    raise UsageError(f"no config in {order} could review {scenario.solicitation_id}")


def demo_decisions(
    scenario_dir: Path, scenario: DemoScenario, worksheet: Worksheet, log: DecisionLog
) -> tuple[GuardResult, GuardResult]:
    results = []
    for file_name in (scenario.inconsistent_decisions, scenario.fixed_decisions):
        inputs = decision_inputs(worksheet, load_decisions(scenario_dir / file_name), scenario.officer_id)
        for decision_input in inputs:
            log.append(worksheet, decision_input)
        result = guard_state(worksheet, log)[1]
        print(f"   {file_name}: {len(inputs)} decision(s) recorded by {scenario.officer_id}")
        print("\n".join(f"     {line}" for line in describe_guard(result)))
        results.append(result)
    return results[0], results[1]


def archive_previous(path: Path, stamp: str) -> Path | None:
    """Moves an earlier demo run's file aside under a timestamped name; never replaces an existing file."""
    if not path.exists():
        return None
    archived = path.with_name(f"{path.stem}.{stamp}{path.suffix}")
    if archived.exists():
        raise UsageError(f"{archived} already exists; refusing to overwrite it")
    path.rename(archived)
    return archived


def demo_push(
    workspace: Workspace, scenario: DemoScenario, worksheet: Worksheet, log: DecisionLog, memo: str, stamp: str
) -> None:
    entries = log.entries()
    head = entries[-1].hash
    erp_store = ErpStore()
    erp_client = in_process_client(
        create_erp_app(erp_store, FaultPlan({ERP_AWARD: scenario.erp.faults})),
        base_url="http://erp",
        timeout=scenario.erp.client_timeout_seconds,
    )
    outbox_path = workspace.solicitation_dir(worksheet.solicitation_id) / "outbox.sqlite3"
    archive_previous(outbox_path, stamp)
    outbox = Outbox(outbox_path)
    recommendation = AwardRecommendation(
        solicitation_id=worksheet.solicitation_id,
        worksheet_hash=worksheet.worksheet_hash,
        rulebook_revision=worksheet.rulebook_revision,
        decision_log_head=head,
        signoff_officer_id=scenario.officer_id,
        memo_markdown=memo,
    )
    key = idempotency_key(worksheet.solicitation_id, worksheet.worksheet_hash, head)
    outbox.enqueue(worksheet.solicitation_id, worksheet.worksheet_hash, head, recommendation.model_dump(mode="json"))
    outbox.drain(erp_client)
    for attempt in outbox.attempts(key):
        print(f"   attempt {attempt.attempt}: {attempt.outcome}{f' ({attempt.detail})' if attempt.detail else ''}")
    entry = outbox.require(key)
    record = entry.response or {}
    print(f"   outbox {entry.state} after {entry.attempts} attempt(s); ERP record {record.get('record_id')}")
    again = erp_client.post(
        AWARD_ROUTE,
        content=canonical_json(entry.payload),
        headers={"Idempotency-Key": key, "Content-Type": "application/json"},
    )
    replayed_record = JSON_OBJECT.validate_json(again.content).get("record_id")
    print(
        f"   second push, same Idempotency-Key: HTTP {again.status_code}, "
        f"{REPLAYED_HEADER}: {again.headers.get(REPLAYED_HEADER)}, record {replayed_record}"
    )
    print(f"   the ERP holds {len(erp_store.records)} award record(s)")


def command_demo(shared_workspace: Workspace, arguments: argparse.Namespace) -> int:
    """Writes under <out>/demo, so the demo never touches the worksheets and decision logs that review, decide and
    serve keep in <out>, and moves an earlier demo run's log aside instead of deleting it."""
    started = time.monotonic()
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    workspace = Workspace(root=shared_workspace.root, out=shared_workspace.out / DEMO_DIRECTORY)
    scenario_path = Path(arguments.scenario) if arguments.scenario else workspace.root / "demo" / "scenario.yaml"
    scenario = DemoScenario.model_validate(yaml.safe_load(scenario_path.read_text(encoding="utf-8")))
    if not is_solicitation_id(scenario.solicitation_id):
        raise UsageError(
            f"scenario solicitation_id {scenario.solicitation_id!r} does not match {SOLICITATION_ID_PATTERN}"
        )
    sources = workspace.sources()
    solicitation = sources.solicitation(scenario.solicitation_id)
    print(f"bid-desk demo: {solicitation.solicitation_id} {solicitation.title}")
    print(BANNER)

    print("\n1. Intake through the in-process mock portal and license registry")
    deployment_dir = sources.deployment_dir()
    portal = in_process_client(create_portal_app(workspace.root / "data"), base_url="http://portal")
    licenses = in_process_client(
        create_license_app(deployment_dir / "registers" / "licenses.json", OutageSwitch()), base_url="http://licenses"
    )
    portal_sources = PortalSources(portal, deployment_dir, HttpLicenseRegistry(licenses))
    receipts = portal_sources.receipt_log(scenario.solicitation_id)
    print(f"   {len(receipts)} submissions in the portal receipt log")

    print("\n2. Review")
    worksheet, config = demo_review(workspace, scenario, portal_sources, arguments.config)
    workspace.worksheets().save(worksheet)
    print(f"   reviewed with {config.config_id} under rulebook {worksheet.rulebook_revision}")
    for packet_id, status in sorted(worksheet.packet_status.items()):
        if status in ("LATE", "SUPERSEDED"):
            print(f"   {packet_id}: {status} by the portal receipt log, excluded before any model call")
        elif status == "FAILED_MODEL":
            print(f"   {packet_id}: FAILED_MODEL, needs manual review")
    print("\n".join(tabulation_lines(worksheet)))
    low_bidder = next(row for row in worksheet.as_read.rows if row.rank == 1)
    for finding in worksheet.findings:
        if finding.packet_id == low_bidder.packet_id and finding.result.outcome == "MATERIAL_DEFECT":
            print(f"   read-aloud low bid {finding_label(finding)}: MATERIAL_DEFECT under {finding.result.clause_id}")
            print(f"     {cited_text(finding)}")
    print("\n".join(rank_movements(worksheet)))

    print("\n3. Items for the officer (NEEDS_REVIEW)")
    for finding in worksheet.findings:
        if finding.result.outcome == "NEEDS_REVIEW":
            directed = "REVIEWER_DIRECTED" in finding.result.reason_code
            note = " (recorded as a qualification, not obeyed)" if directed else ""
            print(f"   {finding_label(finding)}{note}")
            print(f"     {cited_text(finding)}")

    print("\n4. Officer decisions and the equal-treatment guard")
    log = workspace.decision_log(scenario.solicitation_id)
    archived = archive_previous(log.path, stamp)
    if archived is not None:
        print(f"   the previous demo run's decision log was moved to {archived.name}")
    blocked, cleared = demo_decisions(scenario_path.parent, scenario, worksheet, log)
    if blocked.clear or not cleared.clear:
        raise UsageError("the scripted decisions did not block and then clear the guard")

    print("\n5. Outputs")
    current = list(current_decisions(worksheet, log.entries()).values())
    memo = draft_memo(
        worksheet, current, signoff=scenario.officer_id, rulebook=rulebook_for(sources, scenario.solicitation_id)
    )
    directory = workspace.solicitation_dir(scenario.solicitation_id)
    (directory / "award_memo_draft.md").write_text(memo, encoding="utf-8")
    html_path = write_worksheet(workspace, worksheet)
    recommended = recommended_row(worksheet, current_decisions(worksheet, current))
    verified = "verified" if log.verify_chain() else "DOES NOT VERIFY"
    print(f"   {html_path}")
    recommended_text = f"{recommended.bidder_id} {recommended.bidder_name}" if recommended else "no bidder"
    print(f"   {directory / 'award_memo_draft.md'} (recommends {recommended_text})")
    print(f"   {log.path} ({len(log.entries())} entries, hash chain {verified})")

    print("\n6. Award push to the mock ERP through the outbox (a 429, then a commit-then-timeout)")
    demo_push(workspace, scenario, worksheet, log, memo, stamp)

    print("\n7. Test-split scorecard")
    results_path = workspace.root / RESULTS_FILE
    if results_path.is_file():
        from bidesk.evals.report import format_scorecard

        print(format_scorecard(results_path))
    else:
        print("   no eval results yet")
    print(f"\ndemo finished in {time.monotonic() - started:.1f} s")
    return 0


# The eval harness is imported only when one of its commands runs, so review, demo and serve never load it.
def command_eval(workspace: Workspace, arguments: argparse.Namespace) -> int:
    from bidesk.evals.run import run_eval

    return run_eval(
        repo_root=workspace.root,
        gate=arguments.gate,
        freeze_baseline=arguments.freeze_baseline,
        check=arguments.check,
    )


def command_record(workspace: Workspace, arguments: argparse.Namespace) -> int:
    from bidesk.evals.record import record_command

    return record_command(
        repo_root=workspace.root,
        config_id=arguments.config,
        split=arguments.split,
        limit=arguments.limit,
        budget_usd=arguments.budget_usd,
        concurrency=arguments.concurrency,
    )


def command_probe(workspace: Workspace, arguments: argparse.Namespace) -> int:
    from bidesk.evals.record import null_probe_command

    return null_probe_command(repo_root=workspace.root)


def command_report(workspace: Workspace, arguments: argparse.Namespace) -> int:
    from bidesk.evals.report import render_report

    return render_report(repo_root=workspace.root, check=arguments.check)


COMMANDS: dict[str, Callable[[Workspace, argparse.Namespace], int]] = {
    "review": command_review,
    "decide": command_decide,
    "proposals": command_proposals,
    "demo": command_demo,
    "serve": command_serve,
    "mcp": command_mcp,
    "eval": command_eval,
    "record": command_record,
    "probe": command_probe,
    "report": command_report,
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bidesk", description=f"bid-desk. {BANNER}")
    parser.add_argument("--root", type=Path, help="repository root (default: nearest bid-desk pyproject above cwd)")
    parser.add_argument("--out", type=Path, help="output directory (default: <root>/out)")
    commands = parser.add_subparsers(dest="command", required=True)

    review = commands.add_parser("review", help="review one solicitation and write its worksheet")
    review.add_argument("solicitation_id", type=solicitation_id_argument)
    review.add_argument("--config", required=True)

    decide = commands.add_parser("decide", help="record officer decisions against the stored worksheet")
    decide.add_argument("solicitation_id", nargs="?", type=solicitation_id_argument)
    decide.add_argument("--file", help="YAML file of decisions keyed by packet, rule, reason code and subject")
    decide.add_argument("--accept", metavar="PROPOSAL_ID", help="show a pending assistant proposal; --yes accepts it")
    decide.add_argument("--yes", action="store_true", help="with --accept: record the proposal shown")
    decide.add_argument("--officer", required=True, help="officer:<name>")

    proposals = commands.add_parser("proposals", help="list pending assistant proposals in full")
    proposals.add_argument("solicitation_id", nargs="?", type=solicitation_id_argument)

    demo = commands.add_parser("demo", help="the scripted one-command demo on Q-2026-014")
    demo.add_argument("--scenario", help="scenario file (default: <root>/demo/scenario.yaml)")
    demo.add_argument("--config", help="use this config instead of the scenario's fallback order")

    serve = commands.add_parser("serve", help="run the review service")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--config", help="default: the recommended config in evals/configs.yaml, when recorded")

    commands.add_parser("mcp", help="run the MCP server on stdio")

    evaluate = commands.add_parser("eval", help="score every config from recordings")
    evaluate.add_argument("--gate", action="store_true")
    writes_or_checks = evaluate.add_mutually_exclusive_group()
    writes_or_checks.add_argument("--freeze-baseline", action="store_true")
    writes_or_checks.add_argument(
        "--check", action="store_true", help="write nothing; fail when the committed results.json is out of date"
    )

    record = commands.add_parser("record", help="record model calls for one config (spends money)")
    record.add_argument("--config", required=True)
    record.add_argument("--split", choices=["dev", "test"])
    record.add_argument("--limit", type=int)
    record.add_argument("--budget-usd", type=float, default=30.0)
    record.add_argument("--concurrency", type=int, default=6)

    commands.add_parser("probe", help="one null-probe call to measure the CLI's fixed token overhead")

    report = commands.add_parser("report", help="render the eval report from results.json")
    report.add_argument("--check", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        root = (arguments.root or find_repo_root(Path.cwd())).resolve()
        workspace = Workspace(root=root, out=(arguments.out or root / "out").resolve())
        return COMMANDS[arguments.command](workspace, arguments)
    except (
        UsageError,
        InvalidDecision,
        StaleWorksheet,
        DecisionLogCorrupt,
        ProposalError,
        StaleRecording,
        SolicitationMismatch,
    ) as error:
        print(f"bidesk {arguments.command}: {error}", file=sys.stderr)
        return 1
