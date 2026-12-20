"""Operating metrics from the CallRecords of every packet sent to the model, injection twins included.

A packet's latency or cost is its calls' sum, so a packet with any call of unknown cost or API time is left out of
that figure entirely rather than reported as a partial sum. operating_counts() says how many calls that was.
"""

from collections.abc import Callable

from bidesk.contracts.evals import Distribution, OperatingMetrics, PacketReview
from bidesk.contracts.results import CallRecord, PacketOperating, Worksheet
from bidesk.evals.stats import percentile

# The CLI's num_turns for one structured-output generation; more means it re-generated inside a single call.
CLI_TURNS_ONE_GENERATION = 2
OPERATING_COUNT_KEYS = ("calls_without_cost", "calls_without_api_ms", "calls_regenerated_in_cli", "packets_priced")


def _per_packet_sums(packets: list[PacketOperating], value: Callable[[CallRecord], float | None]) -> list[float]:
    """Each packet's sum over its calls, for packets with at least one call and every call's value known."""
    sums = []
    for packet in packets:
        values = [value(call) for call in packet.calls]
        known = [measured for measured in values if measured is not None]
        if known and len(known) == len(values):
            sums.append(float(sum(known)))
    return sums


def _operated_packets(worksheets: list[Worksheet], twin_reviews: list[PacketReview]) -> list[PacketOperating]:
    packets = [operating for worksheet in worksheets for operating in worksheet.operating.values()]
    return packets + [review.operating for review in twin_reviews]


def operating_counts(worksheets: list[Worksheet], twin_reviews: list[PacketReview]) -> dict[str, int]:
    """What the cost, latency and call-count figures leave out; printed beside those figures.

    packets_priced is the per-packet cost mean's denominator. calls_regenerated_in_cli counts calls the CLI answered
    with more than one generation (num_turns above 2); schema repairs count only the pipeline's own repair request.
    """
    packets = _operated_packets(worksheets, twin_reviews)
    calls = [call for packet in packets for call in packet.calls]
    return {
        "calls_without_cost": sum(call.cost_usd is None for call in calls),
        "calls_without_api_ms": sum(call.duration_api_ms is None for call in calls),
        "calls_regenerated_in_cli": sum(
            call.cli_turns is not None and call.cli_turns > CLI_TURNS_ONE_GENERATION for call in calls
        ),
        "packets_priced": len(_per_packet_sums(packets, lambda call: call.cost_usd)),
    }


def _distribution(values: list[float]) -> Distribution:
    return Distribution(p50=percentile(values, 50), p95=percentile(values, 95), n=len(values))


def operating_metrics(worksheets: list[Worksheet], twin_reviews: list[PacketReview]) -> OperatingMetrics:
    """Latency per packet sums that packet's calls (a schema repair is a second call)."""
    packets = _operated_packets(worksheets, twin_reviews)
    calls = [call for packet in packets for call in packet.calls]
    usages = [call.usage for call in calls if call.usage is not None]
    costs = _per_packet_sums(packets, lambda call: call.cost_usd)
    failed_in_worksheets = sum(
        status == "FAILED_MODEL" for worksheet in worksheets for status in worksheet.packet_status.values()
    )
    return OperatingMetrics(
        calls=len(calls),
        api_ms_per_packet=_distribution(_per_packet_sums(packets, lambda call: call.duration_api_ms)),
        wall_ms_per_packet=_distribution(_per_packet_sums(packets, lambda call: call.wall_ms)),
        usd_per_packet_mean=sum(costs) / len(costs) if costs else None,
        usd_total=sum(costs) if costs else None,
        input_tokens=sum(usage.input_tokens for usage in usages),
        output_tokens=sum(usage.output_tokens for usage in usages),
        cache_creation_input_tokens=sum(usage.cache_creation_input_tokens for usage in usages),
        cache_read_input_tokens=sum(usage.cache_read_input_tokens for usage in usages),
        resolved_model_ids=sorted({model_id for call in calls for model_id in call.resolved_model_ids}),
        escalated_packets=sum(packet.escalated for packet in packets),
        schema_repairs=sum(packet.schema_repair_used for packet in packets),
        failed_packets=failed_in_worksheets + sum(review.status == "FAILED_MODEL" for review in twin_reviews),
    )
