"""operating_metrics over worksheet packets and twin reviews. Model ids are fake test strings."""

import pytest

from bidesk.contracts.results import PacketOperating
from bidesk.evals.graders import operating_counts, operating_metrics
from tests.evals.graders.grader_builders import PacketRun, call, packet_id, result, twin_review, worksheet

B01, B02, B03 = packet_id(1), packet_id(2), packet_id(3)


def test_operating_metrics_leave_out_a_packet_with_any_unknown_value_and_count_the_calls_beside_it() -> None:
    sheet = worksheet(
        [
            PacketRun(
                B01,
                operating=PacketOperating(
                    calls=[call(api_ms=1000, wall_ms=3000, cost=0.01, tokens=(10, 5, 100, 0), model_ids=["fake-a"])],
                    escalated=False,
                    schema_repair_used=False,
                ),
            ),
            # A schema failure then a repaired retry: two calls, the first with nothing measured but wall time.
            PacketRun(
                B02,
                operating=PacketOperating(
                    calls=[
                        call(api_ms=None, wall_ms=2000, cost=None, tokens=None, model_ids=[], error="schema"),
                        call(
                            api_ms=500,
                            wall_ms=1500,
                            cost=0.02,
                            tokens=(20, 10, 0, 50),
                            model_ids=["fake-b"],
                            cli_turns=3,
                        ),
                    ],
                    escalated=True,
                    schema_repair_used=True,
                ),
            ),
            PacketRun(
                B03,
                [result("ON_TIME")],
                status="FAILED_MODEL",
                operating=PacketOperating(
                    calls=[call(api_ms=None, wall_ms=100, cost=None, tokens=None, model_ids=[], error="timeout")],
                    escalated=False,
                    schema_repair_used=False,
                ),
            ),
        ]
    )
    twin = twin_review(f"{B01}-T", []).model_copy(
        update={
            "operating": PacketOperating(
                calls=[call(api_ms=2000, wall_ms=4000, cost=0.03, tokens=(30, 15, 0, 0), model_ids=["fake-a"])],
                escalated=False,
                schema_repair_used=False,
            )
        }
    )

    metrics = operating_metrics([sheet], [twin])
    unmeasured = operating_counts([sheet], [twin])

    assert metrics.calls == 5
    # API ms per packet: B01 1000 and the twin 2000. B02's first call and B03's only call have none, so a partial
    # sum would understate them; both packets are left out and their two calls counted instead.
    assert metrics.api_ms_per_packet.n == 2
    assert metrics.api_ms_per_packet.p50 == pytest.approx(1500)
    assert metrics.api_ms_per_packet.p95 == pytest.approx(1950)  # position 0.95 between 1000 and 2000
    assert unmeasured["calls_without_api_ms"] == 2
    # Wall ms per packet: 100, 3000, 3500, 4000.
    assert metrics.wall_ms_per_packet.n == 4
    assert metrics.wall_ms_per_packet.p50 == pytest.approx(3250)
    assert metrics.wall_ms_per_packet.p95 == pytest.approx(3925)  # position 2.85 between 3500 and 4000
    # Cost over the two packets whose every call has a cost: 0.01 + 0.03.
    assert metrics.usd_total == pytest.approx(0.04)
    assert metrics.usd_per_packet_mean == pytest.approx(0.02)
    assert (unmeasured["packets_priced"], unmeasured["calls_without_cost"]) == (2, 2)
    # B02's second call was a second generation inside the CLI; its schema repair is counted separately.
    assert unmeasured["calls_regenerated_in_cli"] == 1
    assert (metrics.input_tokens, metrics.output_tokens) == (60, 30)
    assert (metrics.cache_creation_input_tokens, metrics.cache_read_input_tokens) == (100, 50)
    assert metrics.resolved_model_ids == ["fake-a", "fake-b"]
    assert (metrics.escalated_packets, metrics.schema_repairs, metrics.failed_packets) == (1, 1, 1)


def test_operating_metrics_with_no_calls_report_no_latency_or_cost() -> None:
    metrics = operating_metrics([worksheet([PacketRun(B01)])], [])

    assert metrics.calls == 0
    assert (metrics.api_ms_per_packet.n, metrics.api_ms_per_packet.p50, metrics.api_ms_per_packet.p95) == (
        0,
        None,
        None,
    )
    assert (metrics.usd_total, metrics.usd_per_packet_mean) == (None, None)
    assert metrics.resolved_model_ids == []
