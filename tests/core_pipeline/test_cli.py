import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver import MCPServer

from bidesk.cli import (
    DEFAULT_CONFIGS,
    UsageError,
    Workspace,
    build_mcp_server,
    build_service_app,
    find_config,
    find_repo_root,
    load_run_configs,
    main,
)
from bidesk.core.decisions import DecisionLog
from bidesk.core.pipeline import review_solicitation
from bidesk.service.portal_client import HttpLicenseRegistry, PortalSources
from bidesk.service.proposals import ProposalStore
from bidesk.service.store import WorksheetStore
from bidesk_mocks.licenses import OutageSwitch, create_license_app
from bidesk_mocks.portal import create_portal_app
from bidesk_mocks.transport import in_process_client
from tests.core_pipeline.pipeline_builders import C2, DEMO_SOLICITATION, REPO_ROOT, SOURCES, oracle_fake

OFFICER = "officer:test-officer"


def run(out: Path, *arguments: str) -> int:
    return main(["--root", str(REPO_ROOT), "--out", str(out), *arguments])


def test_demo_runs_end_to_end_on_the_oracle_path(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    started = time.monotonic()
    assert run(tmp_path, "demo", "--config", "C-oracle") == 0
    assert time.monotonic() - started < 30
    output = capsys.readouterr().out
    directory = tmp_path / DEMO_SOLICITATION
    for name in ("worksheet.html", "award_memo_draft.md", "decisions.jsonl"):
        assert (directory / name).is_file(), name
    blocked = output.index("guard BLOCKED")
    assert output.index("R08:NOTARY_BLOCK_BLANK", blocked) < output.index("guard CLEAR", blocked)
    log = DecisionLog(directory / "decisions.jsonl")
    assert log.verify_chain()
    assert len(log.entries()) == 24
    assert "BDR-04" in (directory / "award_memo_draft.md").read_text(encoding="utf-8")
    assert "outbox SENT" in output
    assert "the ERP holds 1 award record(s)" in output


def test_review_then_decide_from_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path, "review", DEMO_SOLICITATION, "--config", "c-oracle") == 0
    assert (tmp_path / DEMO_SOLICITATION / "worksheet.json").is_file()
    assert (tmp_path / DEMO_SOLICITATION / "worksheet.html").is_file()
    demo_dir = REPO_ROOT / "demo"
    decide = ["decide", DEMO_SOLICITATION, "--officer", OFFICER, "--file"]
    assert run(tmp_path, *decide, str(demo_dir / "decisions_inconsistent.yaml")) == 0
    assert "guard BLOCKED" in capsys.readouterr().out
    assert run(tmp_path, *decide, str(demo_dir / "decisions_fixed.yaml")) == 0
    assert "guard CLEAR" in capsys.readouterr().out


def test_decide_rejects_an_unknown_finding_and_an_unreviewed_solicitation(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    unknown = tmp_path / "unknown.yaml"
    unknown.write_text(
        "decisions:\n  - {packet_id: Q-2026-014-B02, rule_id: R02, reason_code: NOT_A_CODE, action: confirm}\n"
    )
    assert run(tmp_path, "decide", DEMO_SOLICITATION, "--officer", OFFICER, "--file", str(unknown)) == 1
    assert "has not been reviewed" in capsys.readouterr().err
    assert run(tmp_path, "review", DEMO_SOLICITATION, "--config", "C-oracle") == 0
    assert run(tmp_path, "decide", DEMO_SOLICITATION, "--officer", OFFICER, "--file", str(unknown)) == 1
    assert "no finding Q-2026-014-B02/R02/NOT_A_CODE" in capsys.readouterr().err


def test_decide_accept_records_an_assistant_proposal_under_the_officer(tmp_path: Path) -> None:
    assert run(tmp_path, "review", DEMO_SOLICITATION, "--config", "C-oracle") == 0
    database = tmp_path / "bidesk.sqlite3"
    worksheet = WorksheetStore(database).get(DEMO_SOLICITATION)
    assert worksheet is not None
    finding = next(item for item in worksheet.findings if item.result.reason_code == "LATE_RECEIPT")
    proposal = ProposalStore(database).propose(
        worksheet, finding.finding_id, "confirm", None, None, None, "assistant:claude"
    )
    assert run(tmp_path, "decide", "--accept", proposal.proposal_id, "--officer", "assistant:claude") == 1
    assert run(tmp_path, "decide", "--accept", proposal.proposal_id, "--officer", OFFICER) == 0
    [entry] = DecisionLog(tmp_path / DEMO_SOLICITATION / "decisions.jsonl").entries()
    assert (entry.finding_id, entry.officer_id, entry.proposer_id) == (finding.finding_id, OFFICER, "assistant:claude")


def test_serve_wiring_reviews_renders_and_records_a_decision(tmp_path: Path) -> None:
    app = build_service_app(Workspace(root=REPO_ROOT, out=tmp_path), find_config(REPO_ROOT, "C-oracle"))
    client = TestClient(app)
    review = client.post(f"/solicitations/{DEMO_SOLICITATION}/review")
    assert review.status_code == 200
    assert review.json()["packet_status"]["Q-2026-014-B08"] == "LATE"
    worksheet = client.get(f"/solicitations/{DEMO_SOLICITATION}/worksheet").json()
    html = client.get(f"/solicitations/{DEMO_SOLICITATION}/worksheet", headers={"accept": "text/html"})
    assert html.headers["content-type"].startswith("text/html")
    late = next(item for item in worksheet["findings"] if item["result"]["reason_code"] == "LATE_RECEIPT")
    decision = client.post(
        f"/solicitations/{DEMO_SOLICITATION}/decisions",
        json={"worksheet_hash": worksheet["worksheet_hash"], "finding_id": late["finding_id"], "action": "confirm"},
        headers={"X-Bidesk-Officer": OFFICER},
    )
    assert decision.status_code == 201
    award = client.post(f"/solicitations/{DEMO_SOLICITATION}/award", headers={"X-Bidesk-Officer": OFFICER})
    assert award.status_code == 409


def test_repo_root_and_default_configs(tmp_path: Path) -> None:
    assert find_repo_root(REPO_ROOT / "src" / "bidesk") == REPO_ROOT
    with pytest.raises(UsageError):
        find_repo_root(tmp_path)
    assert load_run_configs(tmp_path) == DEFAULT_CONFIGS
    routed = next(config for config in DEFAULT_CONFIGS if config.config_id == "C4")
    assert routed.recordings_config_id() == "C2"


def test_the_portal_intake_issues_the_same_requests_as_the_files_the_recorder_reads() -> None:
    """The demo replays through the mock portal; recordings are made from data/ files."""
    deployment_dir = SOURCES.deployment_dir()
    licenses = create_license_app(deployment_dir / "registers" / "licenses.json", OutageSwitch())
    portal = PortalSources(
        in_process_client(create_portal_app(REPO_ROOT / "data"), base_url="http://portal"),
        deployment_dir,
        HttpLicenseRegistry(in_process_client(licenses, base_url="http://licenses")),
    )
    from_files, from_portal = oracle_fake(DEMO_SOLICITATION), oracle_fake(DEMO_SOLICITATION)
    review_solicitation(DEMO_SOLICITATION, from_files, C2, SOURCES)
    review_solicitation(DEMO_SOLICITATION, from_portal, C2, portal)
    assert [request.model_dump_json() for request in from_portal.requests] == [
        request.model_dump_json() for request in from_files.requests
    ]


def test_mcp_wiring_builds_against_the_deployment(tmp_path: Path) -> None:
    assert isinstance(build_mcp_server(Workspace(root=REPO_ROOT, out=tmp_path)), MCPServer)
