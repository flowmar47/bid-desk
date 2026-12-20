"""load_labels on the repo's own data directory."""

from pathlib import Path

from bidesk.evals.labels import load_labels

REPO_ROOT = Path(__file__).resolve().parents[3]
AS_WRITTEN_CLASSES = {"extension_error", "figures_transposed"}


def test_load_labels_reads_every_label_scenario_and_split() -> None:
    loaded = load_labels(REPO_ROOT)

    assert len(loaded.packets) == 66
    assert sum(label.twin_of is not None for label in loaded.packets.values()) == 6
    assert len(loaded.solicitations) == 8
    assert [scenario.scenario_id for scenario in loaded.guard_scenarios] == [
        f"GS-{number:02d}" for number in range(1, 11)
    ]
    assert (len(loaded.splits["dev"]), len(loaded.splits["test"])) == (3, 5)
    assert set(loaded.splits["dev"]) | set(loaded.splits["test"]) == set(loaded.solicitations)
    defect_classes = {defect.defect_class for label in loaded.packets.values() for defect in label.injected}
    assert defect_classes >= AS_WRITTEN_CLASSES
