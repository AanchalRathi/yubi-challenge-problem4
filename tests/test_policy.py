import pytest

from voiceaudit.models import Severity
from voiceaudit.policy import PolicyError, load_policy


def test_default_policy_loads():
    policy = load_policy()
    assert len(policy.rules) == 7
    assert policy.rule("R2_PII_BEFORE_VERIFICATION").severity == Severity.CRITICAL
    assert policy.rule("R6_CALLING_HOURS").params["earliest_hour"] == 8


def test_duplicate_ids_rejected(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text(
        "rules:\n"
        "  - {id: A, description: d, severity: low}\n"
        "  - {id: A, description: d, severity: low}\n"
    )
    with pytest.raises(PolicyError):
        load_policy(f)


def test_bad_severity_rejected(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text("rules:\n  - {id: A, description: d, severity: scary}\n")
    with pytest.raises(PolicyError):
        load_policy(f)


def test_missing_rules_rejected(tmp_path):
    f = tmp_path / "p.yaml"
    f.write_text("version: 1\n")
    with pytest.raises(PolicyError):
        load_policy(f)