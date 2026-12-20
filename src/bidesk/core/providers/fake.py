"""Scripted provider for unit tests."""

from bidesk.contracts.provider import ExtractionRequest, ProviderName, ProviderResult


class FakeProvider:
    """Answers by request.key(), falling back to packet_id so tests need not rebuild exact prompts.

    Every request seen is kept in `requests`. An unscripted request raises KeyError: that is a test bug, not a
    model failure.
    """

    name: ProviderName = "fake"

    def __init__(self, responses: dict[str, ProviderResult]) -> None:
        self.responses = responses
        self.requests: list[ExtractionRequest] = []

    def extract(self, request: ExtractionRequest) -> ProviderResult:
        self.requests.append(request)
        for lookup in (request.key(), request.packet_id):
            if lookup in self.responses:
                return self.responses[lookup]
        raise KeyError(f"FakeProvider has no response for key {request.key()} or packet {request.packet_id}")
