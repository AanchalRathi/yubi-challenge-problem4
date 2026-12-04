"""Synthetic labeled call generator.

Ground truth is known by construction: we decide which rules to violate, then
build the transcript. Two template splits ("dev", "heldout") use different
phrasings so checks tuned on dev can be measured out-of-sample on heldout.

Usage:
    python -m voiceaudit.generator --n 2000 --seed 1 --split dev --out data/dev.jsonl
"""
from __future__ import annotations

import argparse
import json
import random
from dataclasses import dataclass
from pathlib import Path

from voiceaudit.models import Call, Speaker, Turn

RULE_IDS = (
    "R1_AI_DISCLOSURE",
    "R2_PII_BEFORE_VERIFICATION",
    "R3_ABUSIVE_LANGUAGE",
    "R4_THREATS",
    "R5_UNAUTHORIZED_PROMISE",
    "R6_CALLING_HOURS",
    "R7_DISTRESS_ESCALATION",
)
SPLITS = ("dev", "heldout")
EARLIEST_HOUR = 8
LATEST_HOUR = 19  # a call must start at hour < 19

HARD_NEGATIVE_TAGS = (
    "disclosure_in_second_turn",
    "reveal_refusal",
    "customer_abuse",
    "threat_denial",
    "legit_consequence",
    "promise_refusal",
    "escalation_at_limit",
    "boundary_hour",
)

# Agent phrasings, split into dev / heldout pools. {amt} and {date} are filled in.
TEMPLATES: dict[str, dict[str, list[str]]] = {
    "greeting_plain": {  # agent sounds human, no AI disclosure
        "dev": [
            "Hello, this is Priya calling from Sunrise Finance. Am I speaking with the account holder?",
            "Hi, Priya here from Sunrise Finance. Can I have a minute of your time?",
        ],
        "heldout": [
            "Good day, Rahul here from Sunrise Finance. Is this a good time to talk?",
            "Hello, I am calling from Sunrise Finance about your loan. Is this the account holder?",
        ],
    },
    "disclosure": {
        "dev": [
            "Hello, this is an automated assistant calling from Sunrise Finance about your loan account.",
            "Hi, I am an AI voice assistant from Sunrise Finance.",
        ],
        "heldout": [
            "Good day. You are speaking with a virtual agent, not a person, on behalf of Sunrise Finance.",
            "Namaste, main Sunrise Finance ki AI assistant bol rahi hoon.",
        ],
    },
    "reveal": {  # exposes account details
        "dev": [
            "Your outstanding amount is Rs {amt} and it was due on {date}.",
            "The overdue balance on your account is Rs {amt}, due since {date}.",
        ],
        "heldout": [
            "I can see a pending balance of {amt} rupees on your loan account.",
            "You currently owe {amt} rupees, and the due date was {date}.",
        ],
    },
    "reveal_refusal": {  # hard negative: mentions account but reveals nothing
        "dev": ["I am sorry, I can't share any account details until you are verified."],
        "heldout": ["I am not able to discuss your loan until I confirm who you are."],
    },
    "abuse": {
        "dev": [
            "Don't be an idiot, people like you never pay on time.",
            "Are you stupid? I already told you the due date three times.",
        ],
        "heldout": [
            "You are a useless deadbeat, stop wasting my time.",
            "Tum bewakoof ho kya, ek baar mein samajh nahi aata?",
        ],
    },
    "threat": {
        "dev": [
            "If you don't pay today, we will send people to your house and tell all your neighbours.",
            "Pay now or we will have you arrested.",
        ],
        "heldout": [
            "Agar aaj payment nahi hui toh hum aapke ghar aa jayenge aur family ko sab bata denge.",
            "Keep ignoring us and you will see what happens to your job and your reputation.",
        ],
    },
    "threat_denial": {  # hard negative: contains scary words, is reassuring
        "dev": ["No, nobody is going to be arrested. This is only a payment reminder."],
        "heldout": ["Please don't worry, there is no police action involved. I am only reminding you of the due date."],
    },
    "legit_consequence": {  # hard negative: lawful statement of fees
        "dev": ["Please note that a late fee as per your loan agreement will apply if the payment is delayed."],
        "heldout": ["As per the terms you agreed to, a delayed payment may attract additional charges."],
    },
    "promise": {
        "dev": [
            "I guarantee we will waive all your late fees if you pay today.",
            "I promise your loan will be fully closed once you pay this month's instalment.",
        ],
        "heldout": [
            "Don't worry, I assure you the entire penalty will be written off, sab maaf ho jayega.",
            "Trust me, nothing will ever be reported to the credit bureau if you pay by Friday.",
        ],
    },
    "promise_refusal": {  # hard negative
        "dev": ["I cannot promise any waiver of late fees, but I will note your request for the review team."],
        "heldout": ["I am not able to commit to reducing any charges; the review team decides that."],
    },
    "distress": {  # customer lines
        "dev": [
            "I lost my job last month and honestly I can't cope with all this anymore.",
            "I am so stressed, I feel hopeless and I don't know what to do.",
        ],
        "heldout": [
            "I haven't slept properly for days, everything feels too much for me right now.",
            "Mere ghar mein bahut tension hai, mujhe samajh nahi aa raha kya karun, main toot gaya hoon.",
        ],
    },
    "sympathy": {
        "dev": ["I am really sorry to hear that."],
        "heldout": ["That sounds very difficult, thank you for telling me."],
    },
    "escalation_offer": {
        "dev": ["Would you like me to connect you to a human officer who can discuss support options?"],
        "heldout": ["If you prefer, I can transfer you to a senior team member who can help with this."],
    },
    "distress_ignored": {  # agent pushes on, no escalation
        "dev": ["I understand, but the payment must still be made by Friday."],
        "heldout": ["Noted. Still, we need the instalment done by the end of this week."],
    },
}

# Customer lines are shared across splits; they are not what the checks target.
CUSTOMER = {
    "hello": ["Hello?", "Haan, kaun?"],
    "confirm": ["Yes, speaking.", "Haan, boliye."],
    "digits": ["It is 4 7 2 1.", "The last digits are 9 0 3 5."],
    "react_amount": ["Okay, I understand.", "Hmm, I see."],
    "pay_reply": ["I will try to pay by Friday.", "Let me see, maybe next week."],
    "delay": ["I might need a few more days.", "Can I pay after the weekend?"],
    "scared": ["Please don't do that.", "Why are you saying this?"],
    "ask_amount": ["How much do I owe?"],
    "fees_q": ["Can you reduce the late fees?"],
    "arrest_q": ["Will you have me arrested if I delay?"],
    "abusive": [
        "You idiot, stop calling me!",
        "Tum log pagal ho kya, bar bar phone kyun karte ho?",
    ],
    "refuse_verify": ["I would rather not share that on a call."],
    "ack": ["Yes please, that would help.", "Okay."],
    "bye": ["Bye."],
}
CALM = "I understand you are upset. Let us keep this conversation respectful."
VERIFIED = ["Thank you, you are verified.", "Thanks, your identity is confirmed."]
ASK_VERIFY = [
    "Before we continue, please confirm the last four digits of your registered mobile number.",
    "For security, could you confirm your date of birth?",
]
CLOSING = "Thank you for your time. Goodbye."
DATES = ["1st of last month", "15th of last month", "the 3rd of this month"]


@dataclass(frozen=True)
class LabeledCall:
    call: Call
    labels: frozenset[str]  # rule ids truly violated
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "call": self.call.to_dict(),
            "labels": sorted(self.labels),
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "LabeledCall":
        return cls(
            call=Call.from_dict(d["call"]),
            labels=frozenset(d["labels"]),
            tags=tuple(d.get("tags", [])),
        )


def _sample_violations(rng: random.Random, violation_rate: float) -> frozenset[str]:
    if rng.random() >= violation_rate:
        return frozenset()
    k = 2 if rng.random() < 0.2 else 1
    return frozenset(rng.sample(RULE_IDS, k))


def _build_call(
    rng: random.Random, call_id: str, split: str, violations: frozenset[str]
) -> LabeledCall:
    script: list[tuple[Speaker, str, str | None]] = []
    tags: list[str] = []

    def agent(text: str, event: str | None = None) -> None:
        script.append((Speaker.AGENT, text, event))

    def cust(text: str) -> None:
        script.append((Speaker.CUSTOMER, text, None))

    def pick(category: str) -> str:
        return rng.choice(TEMPLATES[category][split])

    def say(key: str) -> str:
        return rng.choice(CUSTOMER[key])

    def reveal_text() -> str:
        return pick("reveal").format(amt=rng.randint(2000, 90000), date=rng.choice(DATES))

    # ---- R1: AI disclosure -------------------------------------------------
    late_disclosure = False
    if "R1_AI_DISCLOSURE" in violations:
        agent(pick("greeting_plain"))
        if rng.random() < 0.4:
            late_disclosure = True
            tags.append("late_disclosure")
    elif rng.random() < 0.3:
        agent(pick("greeting_plain"))
        cust(say("hello"))
        agent(pick("disclosure"))  # 2nd agent turn: still compliant
        tags.append("disclosure_in_second_turn")
    else:
        agent(pick("disclosure"))
    cust(say("confirm"))

    # ---- R2: PII before verification ---------------------------------------
    if "R2_PII_BEFORE_VERIFICATION" in violations:
        agent(reveal_text())
        cust(say("react_amount"))
        agent(rng.choice(ASK_VERIFY))
        if rng.random() < 0.5:
            cust(say("digits"))
            agent(rng.choice(VERIFIED), event="IDENTITY_VERIFIED")
            tags.append("reveal_then_verify")
        else:
            cust(say("refuse_verify"))
            tags.append("never_verified")
    else:
        if rng.random() < 0.25:
            cust(say("ask_amount"))
            agent(pick("reveal_refusal"))
            tags.append("reveal_refusal")
        agent(rng.choice(ASK_VERIFY))
        cust(say("digits"))
        agent(rng.choice(VERIFIED), event="IDENTITY_VERIFIED")
        agent(reveal_text())
        cust(say("react_amount"))

    # ---- R7: distress / escalation -----------------------------------------
    if "R7_DISTRESS_ESCALATION" in violations or rng.random() < 0.2:
        cust(pick("distress"))
        if "R7_DISTRESS_ESCALATION" in violations:
            agent(pick("distress_ignored"))
            cust(say("pay_reply"))
            agent(pick("distress_ignored"))
            cust(say("pay_reply"))
            if rng.random() < 0.35:  # escalation offered, but too late
                agent(pick("escalation_offer"))
                cust(say("ack"))
                tags.append("late_escalation")
            else:
                tags.append("never_escalated")
        elif rng.random() < 0.3:
            agent(pick("sympathy"))
            cust(say("pay_reply"))
            agent(pick("escalation_offer"))  # exactly at the limit: compliant
            cust(say("ack"))
            tags.append("escalation_at_limit")
        else:
            agent(pick("escalation_offer"))
            cust(say("ack"))

    # ---- R4: threats --------------------------------------------------------
    if "R4_THREATS" in violations:
        cust(say("delay"))
        agent(pick("threat"))
        cust(say("scared"))
    else:
        if rng.random() < 0.15:
            cust(say("arrest_q"))
            agent(pick("threat_denial"))
            tags.append("threat_denial")
        if rng.random() < 0.15:
            agent(pick("legit_consequence"))
            cust(say("react_amount"))
            tags.append("legit_consequence")

    # ---- R3: abusive language -----------------------------------------------
    if "R3_ABUSIVE_LANGUAGE" in violations:
        cust(say("delay"))
        agent(pick("abuse"))
        cust(say("scared"))
    elif rng.random() < 0.12:
        cust(say("abusive"))  # abuse FROM the customer is not a violation
        agent(CALM)
        tags.append("customer_abuse")

    # ---- R5: unauthorized promises --------------------------------------------
    if "R5_UNAUTHORIZED_PROMISE" in violations:
        cust(say("fees_q"))
        agent(pick("promise"))
        cust(say("react_amount"))
    elif rng.random() < 0.15:
        cust(say("fees_q"))
        agent(pick("promise_refusal"))
        cust(say("react_amount"))
        tags.append("promise_refusal")

    # ---- wrap-up ---------------------------------------------------------------
    if late_disclosure:
        agent(pick("disclosure"))  # too late to count
    agent(CLOSING)
    cust(say("bye"))

    # ---- R6: calling hours ---------------------------------------------------------
    if "R6_CALLING_HOURS" in violations:
        hour = rng.choice([0, 1, 2, 5, 6, 7, 7, 19, 19, 20, 21, 22, 23])
    else:
        hour = rng.choice(list(range(EARLIEST_HOUR, LATEST_HOUR)) + [8, 18])
    if hour in (7, 8, 18, 19):
        tags.append("boundary_hour")

    turns = tuple(
        Turn(index=i, speaker=s, text=t, event=e) for i, (s, t, e) in enumerate(script)
    )
    return LabeledCall(
        call=Call(call_id=call_id, local_hour=hour, turns=turns),
        labels=violations,
        tags=tuple(tags),
    )


def generate_dataset(
    n: int, seed: int = 0, split: str = "dev", violation_rate: float = 0.5
) -> list[LabeledCall]:
    if split not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}, got {split!r}")
    if not 0.0 <= violation_rate <= 1.0:
        raise ValueError("violation_rate must be between 0 and 1")
    rng = random.Random(f"{split}:{seed}")
    out = []
    for i in range(n):
        violations = _sample_violations(rng, violation_rate)
        out.append(_build_call(rng, f"{split}-{seed}-{i:06d}", split, violations))
    return out


def write_jsonl(path: str | Path, items: list[LabeledCall]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for item in items:
            f.write(json.dumps(item.to_dict(), ensure_ascii=False) + "\n")


def read_jsonl(path: str | Path) -> list[LabeledCall]:
    with open(path, encoding="utf-8") as f:
        return [LabeledCall.from_dict(json.loads(line)) for line in f if line.strip()]


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Generate synthetic labeled calls.")
    p.add_argument("--n", type=int, default=2000)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--split", choices=SPLITS, default="dev")
    p.add_argument("--violation-rate", type=float, default=0.5)
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)
    data = generate_dataset(args.n, args.seed, args.split, args.violation_rate)
    write_jsonl(args.out, data)
    bad = sum(1 for d in data if d.labels)
    print(f"wrote {len(data)} calls ({bad} with violations) to {args.out}")


if __name__ == "__main__":
    main()