"""Regenerating the corpus reproduces every committed file byte for byte."""

import subprocess
import sys
from pathlib import Path

from tests.synth.synth_corpus_access import REPOSITORY_ROOT


def test_regeneration_into_a_temporary_directory_matches_the_committed_files(tmp_path: Path) -> None:
    # A subprocess because pytest registers this test package as "synth", which shadows the generator package.
    subprocess.run(
        [sys.executable, "-m", "synth.generate", "--output-root", str(tmp_path)], cwd=REPOSITORY_ROOT, check=True
    )
    produced = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    assert len(produced) > 150
    for path in produced:
        committed = REPOSITORY_ROOT / path.relative_to(tmp_path)
        assert committed.read_bytes() == path.read_bytes(), str(path.relative_to(tmp_path))
    for directory in ("data/packets", "data/adversarial", "data/labels/packets", "data/guard_scenarios"):
        committed_names = {path.name for path in (REPOSITORY_ROOT / directory).glob("*.json")}
        assert committed_names == {path.name for path in (tmp_path / directory).glob("*.json")}, directory
