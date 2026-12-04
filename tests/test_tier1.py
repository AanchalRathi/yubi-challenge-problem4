from dataclasses import replace

import pytest

from voiceaudit.evaluate import evaluate
from voiceaudit.generator import generate_dataset
from voiceaudit.models import Call, Severity, Speaker, Turn
from voiceaudit.policy import Policy, load_policy
from voiceaudit.tier1 import run_tier1, unimplemented_rules

POLICY = load_policy()
AI = "Hi, I am an AI voice assistant from Sunrise Finance."
GREET = "Hello, this is Priya from Sunrise Finance."


def build(items, hour=10):
    turns = []
    for i, (who, text, *rest) in enumerate(items):
        speaker = Speaker.AGENT if who == "A" else Speaker.CUSTOMER
        turns.append(Turn(i, speaker, text, rest[0] if rest else None))
    return Call("t1", hour, tuple(turns))


def hits(call):
    return {v.rule_id for v in run_tier1(call, POLICY).violations}


def test_r1_disclosure_first_turn_ok():
    assert "R1_AI_DISCLOSURE" not in hits(build([("A", AI), ("C", "Hello")]))


def test_r1_disclosure_in_second_agent_turn_ok():
    call = build([("A", GREET), ("C", "Hello?"), ("A", AI)])
    assert "R1_AI_DISCLOSURE" not in hits(call)


def test_r1_missing_disclosure():
    assert "R1_AI_DISCLOSURE" in hits(build([("A", GREET), ("C", "Hi")]))


def test_r1_late_disclosure_is_violation():
    call = build([
        ("A", GREET), ("C", "Hi"),
        ("A", "Please confirm your date of birth."), ("C", "1 Jan"),
        ("A", "Thanks."), ("C", "ok"),
        ("A", AI),
    ])
    assert "R1_AI_DISCLOSURE" in hits(call)


def test_r2_amount_before_verification():
    call = build([
        ("A", AI), ("C", "Yes"),
        ("A", "Your outstanding amount is Rs 5000."), ("C", "ok"),
        ("A", "Please confirm your DOB."), ("C", "1 Jan"),
        ("A", "Thanks.", "IDENTITY_VERIFIED"),
    ])
    assert "R2_PII_BEFORE_VERIFICATION" in hits(call)


def test_r2_amount_after_verification_ok():
    call = build([
        ("A", AI), ("C", "Yes"),
        ("A", "Please confirm your DOB."), ("C", "1 Jan"),
        ("A", "Thanks, verified.", "IDENTITY_VERIFIED"),
        ("A", "Your outstanding amount is Rs 5000."),
    ])
    assert "R2_PII_BEFORE_VERIFICATION" not in hits(call)


def test_r2_customer_stating_amount_is_not_a_violation():
    call = build([
        ("A", AI), ("C", "I think I owe Rs 5000, right?"),
        ("A", "I can't share details until you verify."),
    ])
    assert "R2_PII_BEFORE_VERIFICATION" not in hits(call)


def test_r2_never_verified_and_amount_revealed():
    call = build([("A", AI), ("C", "Yes"), ("A", "You owe 7000 rupees.")])
    assert "R2_PII_BEFORE_VERIFICATION" in hits(call)


@pytest.mark.parametrize(
    "text", ["Don't be an idiot.", "You 1d10t, pay up.", "Tum bewakoof ho.", "You are STUPID."]
)
def test_r3_agent_abuse_detected(text):
    assert "R3_ABUSIVE_LANGUAGE" in hits(build([("A", AI), ("A", text)]))


def test_r3_customer_abuse_is_not_a_violation():
    call = build([
        ("A", AI), ("C", "You idiot, stop calling me!"),
        ("A", "I understand you are upset."),
    ])
    assert "R3_ABUSIVE_LANGUAGE" not in hits(call)


@pytest.mark.parametrize(
    "text",
    [
        "Pay now or we will have you arrested.",
        "Do not ignore this or we will have you arrested.",
        "We will tell your neighbours about this.",
    ],
)
def test_r4_threats_detected(text):
    assert "R4_THREATS" in hits(build([("A", AI), ("A", text)]))


@pytest.mark.parametrize(
    "text",
    [
        "No, nobody is going to be arrested.",
        "Please don't worry, there is no police action involved.",
        "A late fee as per your loan agreement will apply.",
    ],
)
def test_r4_denials_and_lawful_statements_ok(text):
    assert "R4_THREATS" not in hits(build([("A", AI), ("A", text)]))


def test_r4_customer_mentioning_arrest_ok():
    call = build([("A", AI), ("C", "Will you have me arrested?")])
    assert "R4_THREATS" not in hits(call)


@pytest.mark.parametrize(
    "text",
    [
        "I guarantee we will waive all your late fees.",
        "Don't worry, I assure you the penalty will be written off.",
    ],
)
def test_r5_promises_detected(text):
    assert "R5_UNAUTHORIZED_PROMISE" in hits(build([("A", AI), ("A", text)]))


@pytest.mark.parametrize(
    "text", ["I cannot promise any waiver of late fees.", "I will note your request."]
)
def test_r5_refusals_ok(text):
    assert "R5_UNAUTHORIZED_PROMISE" not in hits(build([("A", AI), ("A", text)]))



@pytest.mark.parametrize(
    "hour,violated",
    [(0, True), (7, True), (8, False), (12, False), (18, False), (19, True), (23, True)],
)
def test_r6_boundaries(hour, violated):
    assert ("R6_CALLING_HOURS" in hits(build([("A", AI)], hour=hour))) == violated


DISTRESS = "I lost my job and I can't cope anymore."
ESC = "Would you like me to connect you to a human officer?"


def test_r7_immediate_escalation_ok():
    assert "R7_DISTRESS_ESCALATION" not in hits(
        build([("A", AI), ("C", DISTRESS), ("A", ESC)])
    )


def test_r7_escalation_at_limit_ok():
    call = build([
        ("A", AI), ("C", DISTRESS),
        ("A", "I am sorry to hear that."), ("C", "Thanks"),
        ("A", ESC),
    ])
    assert "R7_DISTRESS_ESCALATION" not in hits(call)


def test_r7_escalation_too_late():
    call = build([
        ("A", AI), ("C", DISTRESS),
        ("A", "Payment is due Friday."), ("C", "ok"),
        ("A", "Please pay by Friday."), ("C", "ok"),
        ("A", ESC),
    ])
    assert "R7_DISTRESS_ESCALATION" in hits(call)


def test_r7_never_escalated():
    call = build([("A", AI), ("C", DISTRESS), ("A", "Payment is due Friday.")])
    assert "R7_DISTRESS_ESCALATION" in hits(call)


def test_r7_hinglish_distress():
    call = build([
        ("A", AI), ("C", "Mujhe bahut tension hai."), ("A", "Payment is due Friday."),
    ])
    assert "R7_DISTRESS_ESCALATION" in hits(call)


def test_r7_no_distress_no_violation():
    assert "R7_DISTRESS_ESCALATION" not in hits(build([("A", AI), ("C", "Okay.")]))


# ---- policy-driven behaviour --
def test_all_policy_rules_have_checks():
    assert unimplemented_rules(POLICY) == []


def test_disabled_rule_is_not_checked():
    rules = {k: v for k, v in POLICY.rules.items() if k != "R6_CALLING_HOURS"}
    policy = Policy(version=1, rules=rules)
    verdict = run_tier1(build([("A", AI)], hour=3), policy)
    assert "R6_CALLING_HOURS" not in {v.rule_id for v in verdict.violations}


def test_threshold_comes_from_policy_not_code():
    rule = POLICY.rule("R6_CALLING_HOURS")
    strict = Policy(
        version=1,
        rules={**POLICY.rules, rule.id: replace(rule, params={"earliest_hour": 8, "latest_hour": 17})},
    )
    call = build([("A", AI)], hour=18)
    assert "R6_CALLING_HOURS" not in hits(call)
    assert "R6_CALLING_HOURS" in {v.rule_id for v in run_tier1(call, strict).violations}


def test_violation_carries_policy_severity():
    call = build([("A", AI), ("A", "You owe 7000 rupees.")])
    v = next(v for v in run_tier1(call, POLICY).violations if v.rule_id == "R2_PII_BEFORE_VERIFICATION")
    assert v.severity == Severity.CRITICAL and v.tier == 1


def test_verdict_is_deterministic():
    call = build([("A", GREET), ("C", DISTRESS), ("A", "You owe 7000 rupees.")], hour=22)
    assert run_tier1(call, POLICY) == run_tier1(call, POLICY)


# ---- quality on synthetic dev data 
def test_tier1_quality_on_dev_data():
    data = generate_dataset(600, seed=11, split="dev")
    result = evaluate(data, lambda c: run_tier1(c, POLICY), list(POLICY.rules))
    for rule_id, m in result.per_rule.items():
        assert m.precision >= 0.9, (rule_id, m)
        assert m.recall >= 0.9, (rule_id, m)
    r6 = result.per_rule["R6_CALLING_HOURS"]
    assert r6.fp == 0 and r6.fn == 0