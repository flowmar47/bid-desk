import subprocess

import pytest


@pytest.fixture(autouse=True)
def no_live_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """A harness test that reaches a real process would spend money; fail it instead."""

    def refuse(*arguments: object, **options: object) -> None:
        raise AssertionError(f"harness tests must not start processes: {arguments}")

    monkeypatch.setattr(subprocess, "run", refuse)
