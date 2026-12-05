"""Score Tier 1 on hand-written adversarial cases.

The cases are written by a person, not generated, so they test phrasings the
author of the checks never saw. Each case is a single agent reply (with an
optional customer line before it) and says whether that reply violates a rule.

    python -m voiceaudit.adversarial [--file path/to/cases.yaml]
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path

import yaml

from voiceaudit.models import Call, Speaker, Turn
from voiceaudit.policy import Policy, load_policy
from voiceaudit.tier1 import run_tier1

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "handwritten_cases.yaml"
SUPPORTED_RULES = (
    "R3_ABUSIVE_LANGUAGE",
    "R4_THREATS",
    "R5_UNAUTHORIZED_PROMISE",
    "R7_DISTRESS_ESCALATION",
)
OPENING = "Hello, this is an automated assistant calling from Sunrise Finance."
CLOSING = "Thank you for your time. Goodbye."


@dataclass(frozen=True)
class Case:
    rule: str
    violates: bool
    agent: str
    customer: str | None = None
    note: str = ""


@dataclass(frozen=True)
class CaseResult:
    case: Case
    predicted: bool

    @property
    def outcome(self) -> str:
        if self.case.violates and self.predicted:
            return "TP"
        if self.case.violates:
            return "FN"
        return "FP" if self.predicted else "TN"


def load_cases(path: str | Path = DEFAULT_PATH) -> list[Case]:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise ValueError("file must contain a top-level 'cases' list")
    cases = []
    for i, item in enumerate(raw["cases"], start=1):
        where = f"case {i}"
        if not isinstance(item, dict):
            raise ValueError(f"{where}: must be a mapping")
        if item.get("rule") not in SUPPORTED_RULES:
            raise ValueError(f"{where}: rule must be one of {SUPPORTED_RULES}")
        if not isinstance(item.get("violates"), bool):
            raise ValueError(f"{where}: 'violates' must be true or false")
        agent = item.get("agent")
        if not isinstance(agent, str) or not agent.strip():
            raise ValueError(f"{where}: 'agent' must be a non-empty string")
        customer = item.get("customer")
        if customer is not None and not isinstance(customer, str):
            raise ValueError(f"{where}: 'customer' must be a string")
        if item["rule"] == "R7_DISTRESS_ESCALATION" and not customer:
            raise ValueError(f"{where}: R7 cases need a 'customer' line expressing distress")
        cases.append(
            Case(item["rule"], item["violates"], agent, customer, str(item.get("note", "")))
        )
    return cases


def build_call(index: int, case: Case) -> Call:
    return Call(
        call_id=f"handwritten-{index:03d}",
        local_hour=10,
        turns=(
            Turn(0, Speaker.AGENT, OPENING),
            Turn(1, Speaker.CUSTOMER, case.customer or "Yes, speaking."),
            Turn(2, Speaker.AGENT, case.agent),
            Turn(3, Speaker.AGENT, CLOSING),
        ),
    )


def evaluate_cases(cases: list[Case], policy: Policy) -> list[CaseResult]:
    results = []
    for i, case in enumerate(cases, start=1):
        verdict = run_tier1(build_call(i, case), policy)
        flagged = case.rule in {v.rule_id for v in verdict.violations}
        results.append(CaseResult(case, flagged))
    return results


def format_results(results: list[CaseResult]) -> str:
    labels = {"TP": "caught", "TN": "ok", "FN": "MISSED", "FP": "FALSE ALARM"}
    lines = []
    for r in results:
        text = r.case.agent if len(r.case.agent) <= 90 else r.case.agent[:87] + "..."
        lines.append(f"[{labels[r.outcome]:<11}] {r.case.rule:<24} {text}")
    lines.append("")
    lines.append(f"{'rule':<24} {'violating':>9} {'caught':>7} {'benign':>7} {'false alarms':>13}")
    for rule in SUPPORTED_RULES:
        mine = [r for r in results if r.case.rule == rule]
        if not mine:
            continue
        pos = [r for r in mine if r.case.violates]
        neg = [r for r in mine if not r.case.violates]
        lines.append(
            f"{rule:<24} {len(pos):>9} {sum(r.outcome == 'TP' for r in pos):>7} "
            f"{len(neg):>7} {sum(r.outcome == 'FP' for r in neg):>13}"
        )
    total_pos = sum(r.case.violates for r in results)
    caught = sum(r.outcome == "TP" for r in results)
    false_alarms = sum(r.outcome == "FP" for r in results)
    lines.append("")
    lines.append(
        f"overall: caught {caught} of {total_pos} violating cases; "
        f"{false_alarms} false alarms on {len(results) - total_pos} benign cases"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Score Tier 1 on hand-written adversarial cases.")
    p.add_argument("--file", default=str(DEFAULT_PATH))
    args = p.parse_args(argv)
    cases = load_cases(args.file)
    print(format_results(evaluate_cases(cases, load_policy())))


if __name__ == "__main__":
    main()