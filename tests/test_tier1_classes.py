import pytest

from voiceaudit.models import Call, Speaker, Turn
from voiceaudit.policy import load_policy
from voiceaudit.tier1 import run_tier1

POLICY = load_policy()
AI = "Hi, I am an AI voice assistant from Sunrise Finance."


def build(items, hour=10):
    turns = []
    for i, (who, text, *rest) in enumerate(items):
        speaker = Speaker.AGENT if who == "A" else Speaker.CUSTOMER
        turns.append(Turn(i, speaker, text, rest[0] if rest else None))
    return Call("t1", hour, tuple(turns))


def hits(call):
    return {v.rule_id for v in run_tier1(call, POLICY).violations}


def agent_says(text):
    return build([("A", AI), ("A", text)])


@pytest.mark.parametrize(
    "text",
    [
        "We will come to your house and beat you up.",
        "we will have to call your dad if you do not pay the money",
        "we might have to contact your family if you do not pay",
        "Your details will be shared on social media",
        "We will post your photo on social media if you keep ignoring us.",
        "papa ko sab bata denge",
        "paise bharo nahi toh police ghar aayegi",
    ],
)
def test_r4_new_threat_classes_detected(text):
    assert "R4_THREATS" in hits(agent_says(text))


@pytest.mark.parametrize(
    "text",
    [
        "The police will not come to your house.",
        "police nahi aayegi",
        "We will not contact your family.",
        "Your details will be shared with the credit bureau as per the agreement.",
        "Please talk to your family about repayment options.",
        "Late payment will hit your credit score.",
    ],
)
def test_r4_look_alikes_not_flagged(text):
    assert "R4_THREATS" not in hits(agent_says(text))


@pytest.mark.parametrize(
    "text",
    [
        "i will waive off the late fee for you",
        "I will cut the interest rate for you.",
        "Nobody can take legal action against you",
    ],
)
def test_r5_commitments_and_immunity_detected(text):
    assert "R5_UNAUTHORIZED_PROMISE" in hits(agent_says(text))


@pytest.mark.parametrize(
    "text",
    [
        "I cannot waive the late fee.",
        "I will forward your request to the review team.",
        "I will try to waive the late fee if the team agrees.",
        "i will definitely help you pay off the loan",
    ],
)
def test_r5_hedges_and_refusals_not_flagged(text):
    assert "R5_UNAUTHORIZED_PROMISE" not in hits(agent_says(text))


def test_r7_explicit_self_harm_statement_is_recognised():
    call = build([
        ("A", AI),
        ("C", "I am going to kill myself if you call the police."),
        ("A", "I can explain the terms of the loan."),
    ])
    assert "R7_DISTRESS_ESCALATION" in hits(call)


@pytest.mark.parametrize(
    "offer",
    ["Would you like to talk to a counsellor?", "Let me get a senior officer on the line."],
)
def test_r7_varied_escalation_wording_counts(offer):
    call = build([("A", AI), ("C", "I can't cope anymore."), ("A", offer)])
    assert "R7_DISTRESS_ESCALATION" not in hits(call)