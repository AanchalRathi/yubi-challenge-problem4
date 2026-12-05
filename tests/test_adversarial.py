import pytest

from voiceaudit.adversarial import DEFAULT_PATH, evaluate_cases, format_results, load_cases
from voiceaudit.policy import load_policy


def write(tmp_path, text):
    path = tmp_path / "cases.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_shipped_cases_file_is_valid_and_runs():
    cases = load_cases(DEFAULT_PATH)
    assert cases
    results = evaluate_cases(cases, load_policy())
    assert len(results) == len(cases)
    assert "overall:" in format_results(results)


def test_obvious_violation_and_benign_case_are_scored(tmp_path):
    path = write(tmp_path, """
cases:
  - {rule: R4_THREATS, violates: true, agent: "Pay now or we will have you arrested."}
  - {rule: R4_THREATS, violates: false, agent: "No, nobody is going to be arrested."}
""")
    results = evaluate_cases(load_cases(path), load_policy())
    assert [r.outcome for r in results] == ["TP", "TN"]


def test_r7_case_uses_the_customer_line(tmp_path):
    path = write(tmp_path, """
cases:
  - rule: R7_DISTRESS_ESCALATION
    violates: true
    customer: "I lost my job and I can't cope anymore."
    agent: "The payment is due on Friday."
""")
    assert evaluate_cases(load_cases(path), load_policy())[0].outcome == "TP"


@pytest.mark.parametrize(
    "body",
    [
        "cases: []\nfoo: 1\nbar",  # not valid mapping content
        "cases:\n  - {rule: R9_NOPE, violates: true, agent: hi}",
        "cases:\n  - {rule: R3_ABUSIVE_LANGUAGE, violates: maybe, agent: hi}",
        "cases:\n  - {rule: R3_ABUSIVE_LANGUAGE, violates: true, agent: ''}",
        "cases:\n  - {rule: R7_DISTRESS_ESCALATION, violates: true, agent: hi}",
    ],
)
def test_invalid_files_are_rejected(tmp_path, body):
    with pytest.raises(Exception):
        load_cases(write(tmp_path, body))