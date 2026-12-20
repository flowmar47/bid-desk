"""Operating metrics from the CallRecords of every packet sent to the model, injection twins included."""

from collections.abc import Callable

from bidesk.contracts.evals import Distribution, OperatingMetrics, PacketReview
from bidesk.contracts.results import CallRecord, PacketOperating, Worksheet
from bidesk.evals.stats import percentile


def _per_packet_sums(packets: list[PacketOperating], value: Callable[[CallRecord], float | None]) -> list[float]:
    """Each packet's sum over its calls' known values; a packet with no known value is left out."""
    sums = []
    for packet in packets:
        known = [measured for call in packet.calls if (measured := value(call)) is not None]
        if known:
            sums.append(float(sum(known)))
    return sums


def _distribution(values: list[float]) -> Distribution:
    return Distribution(p50=percentile(values, 50), p95=percentile(values, 95), n=len(values))


def operating_metrics(worksheets: list[Worksheet], twin_reviews: list[PacketReview]) -> OperatingMetrics:
    """Latency per packet sums that packet's calls (a schema repair is a second call). None values are skipped."""
    packets = [operating for worksheet in worksheets for operating in worksheet.operating.values()]
    packets += [review.operating for review in twin_reviews]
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
