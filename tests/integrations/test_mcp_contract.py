from dataclasses import dataclass
from pathlib import Path

import anyio
import pytest
from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp_types import TextContent, TextResourceContents

from bidesk.contracts.results import Worksheet
from bidesk.core.decisions import DecisionLog
from bidesk.mcp_server.server import clause_uri, create_mcp_server
from bidesk.service.proposals import ProposalStore
from bidesk.service.store import WorksheetStore
from tests.integrations.factories import (
    ASSISTANT,
    OFFICER,
    REVISION,
    SOLICITATION_ID,
    RecordingDecisionLog,
    make_packets,
    make_review_worksheet,
    make_rulebook,
)

EXPECTED_TOOLS = {"list_solicitations", "get_worksheet", "get_finding", "get_evidence", "propose_decision"}


@dataclass
class Deployment:
    server: MCPServer
    proposals: ProposalStore
    worksheet: Worksheet


def deploy(tmp_path: Path) -> Deployment:
    database = tmp_path / "service.sqlite3"
    worksheet = make_review_worksheet()
    worksheets = WorksheetStore(database)
    worksheets.save(worksheet)
    proposals = ProposalStore(database)
    packets = {packet.packet_id: packet for packet in make_packets()}
    server = create_mcp_server(worksheets, proposals, packets.__getitem__, [make_rulebook()], assistant_id=ASSISTANT)
    return Deployment(server, proposals, worksheet)


def error_text(content: list[object]) -> str:
    return " ".join(block.text for block in content if isinstance(block, TextContent))


def test_assistant_lists_reads_proposes_and_an_officer_accepts(tmp_path: Path) -> None:
    deployment = deploy(tmp_path)
    finding = deployment.worksheet.findings[0]

    async def assistant_session() -> str:
        async with Client(deployment.server) as client:
            tools = await client.list_tools()
            assert {tool.name for tool in tools.tools} == EXPECTED_TOOLS
            listed = await client.call_tool("list_solicitations", {})
            assert listed.structured_content == {
                "result": [
                    {
                        "solicitation_id": SOLICITATION_ID,
                        "worksheet_hash": deployment.worksheet.worksheet_hash,
                        "rulebook_revision": REVISION,
                        "finding_count": 3,
                    }
                ]
            }
            view = await client.call_tool("get_worksheet", {"solicitation_id": SOLICITATION_ID})
            assert view.structured_content is not None
            findings = view.structured_content["findings"]
            assert isinstance(findings, list) and len(findings) == 3
            detail = await client.call_tool(
                "get_finding", {"solicitation_id": SOLICITATION_ID, "finding_id": finding.finding_id}
            )
            assert detail.structured_content == finding.model_dump(mode="json")
            evidence = await client.call_tool(
                "get_evidence", {"solicitation_id": SOLICITATION_ID, "finding_id": finding.finding_id}
            )
            assert evidence.structured_content is not None
            assert evidence.structured_content["untrusted_bidder_text"] is True
            assert evidence.structured_content["cited"] == [
                {
                    "citation": finding.result.evidence[0].model_dump(mode="json"),
                    "page_status": "OK",
                    "lines": [
                        {"page": 1, "line": 2, "text": "Total: $1,000,000.00"},
                        {"page": 1, "line": 3, "text": "Notary Public: ____________"},
                    ],
                }
            ]
            proposed = await client.call_tool(
                "propose_decision",
                {
                    "solicitation_id": SOLICITATION_ID,
                    "finding_id": finding.finding_id,
                    "action": "waive",
                    "clause_id": "QPC-3.12",
                    "reason": "Notary block blank; affidavit itself signed.",
                },
            )
            assert proposed.structured_content is not None
            assert proposed.structured_content["status"] == "PENDING"
            assert proposed.structured_content["proposer_id"] == ASSISTANT
            proposal_id = proposed.structured_content["proposal_id"]
            assert isinstance(proposal_id, str)
            return proposal_id

    proposal_id = anyio.run(assistant_session)
    assert [proposal.proposal_id for proposal in deployment.proposals.pending()] == [proposal_id]
    log = RecordingDecisionLog()
    decision = deployment.proposals.accept(proposal_id, OFFICER, deployment.worksheet, log)
    assert log.entries() == [decision]
    assert (decision.finding_id, decision.action, decision.clause_id) == (finding.finding_id, "waive", "QPC-3.12")
    assert (decision.officer_id, decision.proposer_id) == (OFFICER, ASSISTANT)
    assert decision.worksheet_hash == deployment.worksheet.worksheet_hash
    assert deployment.proposals.pending() == []


def test_purchasing_code_clauses_are_resources(tmp_path: Path) -> None:
    deployment = deploy(tmp_path)

    async def read_clause() -> tuple[set[str], str]:
        async with Client(deployment.server) as client:
            listed = await client.list_resources()
            read = await client.read_resource(clause_uri(REVISION, "QPC-3.12"))
            [content] = read.contents
            assert isinstance(content, TextResourceContents)
            return {str(resource.uri) for resource in listed.resources}, content.text

    uris, text = anyio.run(read_clause)
    assert uris == {clause_uri(REVISION, "QPC-R08"), clause_uri(REVISION, "QPC-3.12")}
    assert text.startswith("> FICTIONAL")
    assert "Minor defects may be waived." in text


def test_tool_refusals_reach_the_assistant_as_errors(tmp_path: Path) -> None:
    deployment = deploy(tmp_path)

    async def misuse() -> list[str]:
        async with Client(deployment.server) as client:
            unknown_solicitation = await client.call_tool("get_worksheet", {"solicitation_id": "Q-1999-001"})
            unknown_finding = await client.call_tool(
                "propose_decision", {"solicitation_id": SOLICITATION_ID, "finding_id": "nope", "action": "confirm"}
            )
            bad_action = await client.call_tool(
                "propose_decision",
                {"solicitation_id": SOLICITATION_ID, "finding_id": "nope", "action": "approve"},
            )
            malformed_id = await client.call_tool(
                "propose_decision",
                {"solicitation_id": SOLICITATION_ID.lower(), "finding_id": "nope", "action": "confirm"},
            )
            results = [unknown_solicitation, unknown_finding, bad_action, malformed_id]
            assert all(result.is_error for result in results)
            return [error_text(list(result.content)) for result in results]

    messages = anyio.run(misuse)
    assert "has not been reviewed" in messages[0]
    assert "no finding 'nope'" in messages[1]
    assert "does not match" in messages[3]
    assert deployment.proposals.pending() == []


def test_server_identity_must_be_an_assistant(tmp_path: Path) -> None:
    database = tmp_path / "service.sqlite3"
    packets = {packet.packet_id: packet for packet in make_packets()}
    with pytest.raises(ValueError, match="assistant_id"):
        create_mcp_server(
            WorksheetStore(database), ProposalStore(database), packets.__getitem__, [], assistant_id=OFFICER
        )


def test_an_accepted_mcp_proposal_lands_in_the_core_decision_log(tmp_path: Path) -> None:
    deployment = deploy(tmp_path)
    finding = deployment.worksheet.findings[2]

    async def propose() -> str:
        async with Client(deployment.server) as client:
            proposed = await client.call_tool(
                "propose_decision",
                {"solicitation_id": SOLICITATION_ID, "finding_id": finding.finding_id, "action": "confirm"},
            )
            assert proposed.structured_content is not None
            proposal_id = proposed.structured_content["proposal_id"]
            assert isinstance(proposal_id, str)
            return proposal_id

    proposal_id = anyio.run(propose)
    log = DecisionLog(tmp_path / f"{SOLICITATION_ID}.jsonl")
    decision = deployment.proposals.accept(proposal_id, OFFICER, deployment.worksheet, log)
    assert log.entries() == [decision]
    assert log.verify_chain()
    assert (decision.officer_id, decision.proposer_id) == (OFFICER, ASSISTANT)
