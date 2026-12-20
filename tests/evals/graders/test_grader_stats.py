import pytest

from bidesk.evals.stats import percentile, rule_of_three_upper, wilson


def test_wilson_zero_of_forty_has_a_zero_lower_bound_and_an_upper_bound_near_nine_percent() -> None:
    proportion = wilson(0, 40)
    assert (proportion.num, proportion.den) == (0, 40)
    assert proportion.wilson_lo == 0.0
    assert proportion.wilson_hi == pytest.approx(0.0876, abs=5e-5)


def test_wilson_five_of_ten_is_symmetric_about_one_half() -> None:
    proportion = wilson(5, 10)
    assert proportion.wilson_lo == pytest.approx(0.2366, abs=5e-5)
    assert proportion.wilson_hi == pytest.approx(0.7634, abs=5e-5)


def test_wilson_all_hits_has_an_upper_bound_of_exactly_one() -> None:
    proportion = wilson(40, 40)
    assert proportion.wilson_hi == 1.0
    assert proportion.wilson_lo == pytest.approx(1 - 0.0876, abs=5e-5)


def test_wilson_with_no_trials_has_no_bounds() -> None:
    proportion = wilson(0, 0)
    assert (proportion.num, proportion.den, proportion.wilson_lo, proportion.wilson_hi) == (0, 0, None, None)


@pytest.mark.parametrize(("num", "den"), [(3, 2), (-1, 4), (0, -1)])
def test_wilson_rejects_impossible_counts(num: int, den: int) -> None:
    with pytest.raises(ValueError):
        wilson(num, den)


def test_percentile_of_no_values_is_none() -> None:
    assert percentile([], 50) is None


def test_percentile_of_one_value_is_that_value_at_every_q() -> None:
    assert [percentile([7.0], q) for q in (0, 50, 95, 100)] == [7.0, 7.0, 7.0, 7.0]


def test_percentile_interpolates_linearly_between_closest_ranks_of_unsorted_values() -> None:
    values = [4.0, 1.0, 3.0, 2.0]
    assert percentile(values, 0) == 1.0
    assert percentile(values, 50) == pytest.approx(2.5)
    # position 3 * 0.95 = 2.85, between 3.0 and 4.0
    assert percentile(values, 95) == pytest.approx(3.85)
    assert percentile(values, 100) == 4.0


@pytest.mark.parametrize("q", [-1, 100.5])
def test_percentile_rejects_q_off_the_hundred_point_scale(q: float) -> None:
    with pytest.raises(ValueError):
        percentile([1.0, 2.0], q)


def test_rule_of_three_upper_bound() -> None:
    assert rule_of_three_upper(0) is None
    assert rule_of_three_upper(30) == pytest.approx(0.1)
    with pytest.raises(ValueError):
        rule_of_three_upper(-1)
