"""The period comparison, checked against examples worked out by hand."""
import pytest

from mergeseason import findings


def test_wilson_range_for_5_of_10():
    low, high = findings.wilson(5, 10)
    assert low == pytest.approx(0.237, abs=0.001) and high == pytest.approx(0.763, abs=0.001)


def test_wilson_range_never_leaves_0_to_1_and_is_none_for_nothing():
    low, high = findings.wilson(0, 12)
    assert low == pytest.approx(0.0, abs=1e-9) and 0.2 < high < 0.3
    low, high = findings.wilson(12, 12)
    assert high == pytest.approx(1.0, abs=1e-9) and 0.7 < low < 0.8
    assert findings.wilson(0, 0) is None


def test_one_table_worked_by_hand():
    # In the period: 10 merged, 90 not. Outside: 30 merged, 70 not.
    # Odds ratio = (10 x 70) / (90 x 30) = 0.259. Expected merged in period = 100 x 40 / 200 = 20.
    # Variance = 100 x 100 x 40 x 160 / (200 x 200 x 199) = 8.040. Chi-square = (10 - 0.5)^2 / 8.040 = 11.22.
    result = findings.mantel_haenszel([(10, 90, 30, 70)])
    assert result["odds_ratio"] == pytest.approx(0.2593, abs=0.0001)
    assert result["chi2"] == pytest.approx(11.22, abs=0.01)
    assert result["p_value"] == pytest.approx(0.0008, abs=0.0002)


def test_no_difference_gives_an_odds_ratio_of_1():
    result = findings.mantel_haenszel([(10, 30, 20, 60), (5, 5, 50, 50)])
    assert result["odds_ratio"] == pytest.approx(1.0)
    assert result["p_value"] > 0.5


def test_tables_with_nothing_to_compare_are_left_out():
    # No PRs in the period, and a repository where nothing was merged at all.
    result = findings.mantel_haenszel([(0, 0, 5, 5), (0, 10, 0, 10), (10, 90, 30, 70)])
    assert result["tables_used"] == 1
    assert findings.mantel_haenszel([(0, 0, 5, 5)]) is None


def test_one_busy_repository_cannot_decide_the_result():
    # Three small repositories each show a lower merge rate in the period (20% against 50%).
    # One huge repository shows no difference. The pooled totals would hide the pattern;
    # the per-repository count and the leave-one-out check keep it visible.
    small = [{"repo": f"small/{i}", "table": (2, 8, 5, 5)} for i in range(3)]
    huge = {"repo": "huge/one", "table": (500, 500, 500, 500)}
    result = findings.compare(small + [huge])
    assert result["with_10_or_more_in_both"] == 4
    assert result["lower_in_period"] == 3
    assert result["mean_rate_in_period"] == pytest.approx((0.2 * 3 + 0.5) / 4)
    assert result["without_largest"]["removed"] == "huge/one"
    assert result["without_largest"]["odds_ratio"] == pytest.approx(0.25)


def test_rates_are_averaged_only_over_repositories_with_10_in_both_groups():
    rows = [{"repo": "a/a", "table": (1, 2, 20, 20)}, {"repo": "b/b", "table": (5, 5, 5, 15)}]
    result = findings.compare(rows)
    assert result["with_10_or_more_in_both"] == 1          # a/a has only 3 first PRs in the period (R7)
    assert result["mean_rate_in_period"] == pytest.approx(0.5)


def test_the_range_for_one_table_matches_the_textbook_formula():
    # For a single table the variance of the log odds ratio is 1/a + 1/b + 1/c + 1/d = 1/10 + 1/90 + 1/30 + 1/70 = 0.15873.
    result = findings.mantel_haenszel([(10, 90, 30, 70)])
    assert result["log_variance"] == pytest.approx(0.15873, abs=0.00001)
    low, high = result["range"]
    assert low == pytest.approx(0.2593 * 2.71828 ** (-1.96 * 0.15873 ** 0.5), rel=0.001)
    assert low < 0.2593 < high < 1                      # the whole range is below 1


def test_first_prs_dropping_more_than_established_ones_worked_by_hand():
    # First PRs: odds ratio 0.2593, variance 0.15873. Established: (30, 70, 30, 70) has odds ratio 1 and
    # variance 1/30 + 1/70 + 1/30 + 1/70 = 0.09524. Ratio = 0.2593. z = ln(0.2593) / sqrt(0.25397) = -2.679, p = 0.0074.
    result = findings.drop_compared([{"repo": "a/a", "table": (10, 90, 30, 70)}], [{"repo": "a/a", "table": (30, 70, 30, 70)}])
    assert result["ratio"] == pytest.approx(0.2593, abs=0.0001)
    assert result["p_value"] == pytest.approx(0.0074, abs=0.0003)
    assert result["range"][1] < 1


def test_the_same_drop_in_both_groups_is_no_difference():
    rows = [{"repo": "a/a", "table": (10, 90, 30, 70)}, {"repo": "b/b", "table": (5, 20, 20, 30)}]
    result = findings.drop_compared(rows, rows)
    assert result["ratio"] == pytest.approx(1.0) and result["p_value"] == pytest.approx(1.0)


def test_only_repositories_where_both_groups_can_be_compared_are_used():
    first = [{"repo": "a/a", "table": (10, 90, 30, 70)}, {"repo": "only/first", "table": (1, 9, 3, 7)}, {"repo": "c/c", "table": (2, 8, 5, 5)}]
    other = [{"repo": "a/a", "table": (30, 70, 30, 70)}, {"repo": "c/c", "table": (0, 0, 9, 1)}]      # c/c has no established PRs in the period
    assert findings.drop_compared(first, other)["repositories"] == 1
    assert findings.drop_compared(first, []) is None


def test_size_and_reply_groups_have_plain_edges():
    assert [findings.size_group(n) for n in (0, 10, 11, 50, 51, 200, 201, 1000, 1001, None)] == [
        "1 to 10 lines", "1 to 10 lines", "11 to 50 lines", "11 to 50 lines", "51 to 200 lines", "51 to 200 lines",
        "201 to 1,000 lines", "201 to 1,000 lines", "More than 1,000 lines", None]
    base = {"opened": "2026-01-01T00:00:00Z", "ready_at": None, "reply7_any": 1}
    wait = lambda **change: findings.wait_group({**base, **change})  # noqa: E731
    assert wait(first_reply_at="2026-01-02T00:00:00Z") == "Within a day"
    assert wait(first_reply_at="2026-01-02T00:00:01Z") == "Within a week"
    assert wait(first_reply_at="2026-01-20T00:00:00Z") == "After more than a week"
    assert wait(first_reply_at=None, reply7_any=0) == "No reply from another person"
    # A draft is timed from when it was marked ready, and one never marked ready is not timed at all.
    assert wait(first_reply_at="2026-01-10T12:00:00Z", ready_at="2026-01-10T00:00:00Z") == "Within a day"
    assert wait(first_reply_at=None, reply7_any=None) is None
