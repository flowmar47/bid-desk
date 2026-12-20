"""Providers behind the frozen Provider protocol. The Anthropic SDK provider lives in .anthropic_sdk and is imported
only where it is used, so replay and evaluation never load the SDK."""

from bidesk.core.providers.claude_cli import ClaudeCLIProvider, CommandRunner, CompletedCommand
from bidesk.core.providers.fake import FakeProvider
from bidesk.core.providers.free_form import FreeFormParseError, parse_free_form_extraction
from bidesk.core.providers.oracle import OracleProvider
from bidesk.core.providers.recording import RecordingProvider, RecordingStore, ReplayProvider

__all__ = [
    "ClaudeCLIProvider",
    "CommandRunner",
    "CompletedCommand",
    "FakeProvider",
    "FreeFormParseError",
    "OracleProvider",
    "RecordingProvider",
    "RecordingStore",
    "ReplayProvider",
    "parse_free_form_extraction",
]
