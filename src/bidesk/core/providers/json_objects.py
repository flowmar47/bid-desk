"""One validated entry point for untyped JSON objects: CLI stdout, tool input, label files."""

from pydantic import JsonValue, TypeAdapter

JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
