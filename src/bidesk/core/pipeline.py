"""Review pipeline: intake, extraction, citation verification, rules and solicitation assembly.

Interface frozen for wave 2; the integrator replaces the bodies.
"""

from bidesk.contracts.evals import PacketReview
from bidesk.contracts.provider import Provider, RunConfig, Sources
from bidesk.contracts.results import Worksheet


def review_solicitation(solicitation_id: str, provider: Provider, config: RunConfig, sources: Sources) -> Worksheet:
    """The receipt log decides LATE and SUPERSEDED; only operative packets reach the provider."""
    raise NotImplementedError


def review_packet(packet_id: str, provider: Provider, config: RunConfig, sources: Sources) -> PacketReview:
    """One packet against its solicitation, outside any tabulation; injection twins go through here."""
    raise NotImplementedError
