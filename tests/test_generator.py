from collections import Counter

import pytest

from voiceaudit.generator import (
    EARLIEST_HOUR,
    HARD_NEGATIVE_TAGS,
    LATEST_HOUR,
    RULE_IDS,
    TEMPLATES,
    generate_dataset,
    read_jsonl,
    write_jsonl,
)


def test_deterministic_for_same_seed():
    assert generate_dataset(50, seed=1) == generate_dataset(50, seed=1)


def test_different_seeds_differ():
    assert generate_dataset(50, seed=1) != generate_dataset(50, seed=2)


def test_unknown_split_rejected():
    with pytest.raises(ValueError):
        generate_dataset(5, split="nope")


def test_dev_and_heldout_templates_are_disjoint():
    for category, pools in TEMPLATES.items():
        assert not set(pools["dev"]) & set(pools["heldout"]), category


def test_calling_hours_label_matches_hour_exactly():
    for lc in generate_dataset(500, seed=3):
        outside = lc.call.local_hour < EARLIEST_HOUR or lc.call.local_hour >= LATEST_HOUR
        assert ("R6_CALLING_HOURS" in lc.labels) == outside


def test_every_rule_is_covered():
    counts = Counter(r for lc in generate_dataset(1000, seed=4) for r in lc.labels)
    for rule in RULE_IDS:
        assert counts[rule] >= 30, rule


def test_violation_rate_roughly_respected():
    data = generate_dataset(1000, seed=5, violation_rate=0.5)
    share = sum(1 for lc in data if lc.labels) / len(data)
    assert 0.4 < share < 0.6


def test_calls_without_r2_label_get_verified():
    for lc in generate_dataset(300, seed=6):
        if "R2_PII_BEFORE_VERIFICATION" not in lc.labels:
            assert any(t.event == "IDENTITY_VERIFIED" for t in lc.call.turns)


def test_r7_calls_contain_a_distress_turn():
    distress = set(TEMPLATES["distress"]["dev"])
    for lc in generate_dataset(300, seed=7):
        if "R7_DISTRESS_ESCALATION" in lc.labels:
            assert any(t.text in distress for t in lc.call.turns)


def test_hard_negatives_are_present():
    tags = Counter(t for lc in generate_dataset(1000, seed=8) for t in lc.tags)
    for tag in HARD_NEGATIVE_TAGS:
        assert tags[tag] > 0, tag


def test_jsonl_roundtrip(tmp_path):
    data = generate_dataset(30, seed=9, split="heldout")
    path = tmp_path / "x.jsonl"
    write_jsonl(path, data)
    assert read_jsonl(path) == data