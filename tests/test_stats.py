import math
import random

import pytest

from voiceaudit.sampling import sample_audit
from voiceaudit.stats import binom_cdf, clopper_pearson_upper


def test_zero_events_matches_closed_form():
    for n in (10, 100, 300, 1000):
        expected = 1 - 0.05 ** (1 / n)
        assert clopper_pearson_upper(0, n) == pytest.approx(expected, abs=1e-9)


def test_known_value_one_in_ten():
    assert clopper_pearson_upper(1, 10) == pytest.approx(0.3942, abs=1e-3)


def test_bound_grows_with_k_and_shrinks_with_n():
    assert clopper_pearson_upper(0, 200) < clopper_pearson_upper(3, 200) < clopper_pearson_upper(9, 200)
    assert clopper_pearson_upper(2, 400) < clopper_pearson_upper(2, 200)


def test_all_events_gives_one():
    assert clopper_pearson_upper(50, 50) == 1.0


def test_bound_is_never_below_observed_rate():
    for k, n in [(0, 50), (3, 50), (20, 50), (49, 50)]:
        assert clopper_pearson_upper(k, n) >= k / n


def test_invalid_arguments_rejected():
    with pytest.raises(ValueError):
        clopper_pearson_upper(1, 0)
    with pytest.raises(ValueError):
        clopper_pearson_upper(5, 3)
    with pytest.raises(ValueError):
        clopper_pearson_upper(1, 10, confidence=1.0)


def test_binom_cdf_edges():
    assert binom_cdf(-1, 10, 0.3) == 0.0
    assert binom_cdf(10, 10, 0.3) == 1.0
    assert binom_cdf(0, 5, 0.5) == pytest.approx(0.5 ** 5)


def test_coverage_is_at_least_nominal_in_simulation():
    rng = random.Random(0)
    true_p, n, trials = 0.02, 200, 400
    covered = 0
    for _ in range(trials):
        k = sum(rng.random() < true_p for _ in range(n))
        if clopper_pearson_upper(k, n) >= true_p:
            covered += 1
    assert covered / trials >= 0.93


def test_sample_audit_clean_population():
    ids = [f"c{i}" for i in range(1000)]
    audit = sample_audit(ids, lambda cid: set(), 300, seed=1)
    assert audit.missed == 0 and audit.sample_size == 300
    assert audit.miss_rate_upper_bound == pytest.approx(1 - 0.05 ** (1 / 300), abs=1e-9)


def test_sample_audit_counts_misses_and_is_deterministic():
    ids = [f"c{i}" for i in range(1000)]
    bad = {f"c{i}" for i in range(0, 1000, 10)}  # 10% truly violate
    reviewer = lambda cid: {"R5_UNAUTHORIZED_PROMISE"} if cid in bad else set()
    a = sample_audit(ids, reviewer, 300, seed=7)
    b = sample_audit(ids, reviewer, 300, seed=7)
    assert a == b
    assert a.missed_by_rule["R5_UNAUTHORIZED_PROMISE"] == a.missed
    assert a.miss_rate_upper_bound >= a.missed / a.sample_size


def test_sample_audit_only_reviews_the_sample():
    calls = []
    sample_audit([f"c{i}" for i in range(500)], lambda cid: calls.append(cid) or set(), 40, seed=2)
    assert len(calls) == 40 and len(set(calls)) == 40


def test_sample_larger_than_population_uses_everything():
    audit = sample_audit(["a", "b", "c"], lambda cid: set(), 100)
    assert audit.sample_size == 3


def test_empty_population_returns_none():
    assert sample_audit([], lambda cid: set(), 100) is None
    assert math.isfinite(clopper_pearson_upper(0, 1))