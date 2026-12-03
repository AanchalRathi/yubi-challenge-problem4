"""Loads and validates the policy file. Rules are data, not code."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from voiceaudit.models import Severity

DEFAULT_POLICY_PATH = Path(__file__).with_name("policy.yaml")


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Rule:
    id: str
    description: str
    severity: Severity
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Policy:
    version: int
    rules: dict[str, Rule]

    def rule(self, rule_id: str) -> Rule:
        return self.rules[rule_id]


def load_policy(path: str | Path | None = None) -> Policy:
    policy_path = Path(path) if path else DEFAULT_POLICY_PATH
    with open(policy_path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)

    if not isinstance(raw, dict) or not isinstance(raw.get("rules"), list):
        raise PolicyError("policy file must contain a 'rules' list")

    rules: dict[str, Rule] = {}
    for item in raw["rules"]:
        for key in ("id", "description", "severity"):
            if key not in item:
                raise PolicyError(f"rule missing '{key}': {item}")
        try:
            severity = Severity(item["severity"])
        except ValueError:
            raise PolicyError(
                f"invalid severity '{item['severity']}' in rule {item['id']}"
            )
        if item["id"] in rules:
            raise PolicyError(f"duplicate rule id: {item['id']}")
        rules[item["id"]] = Rule(
            id=item["id"],
            description=item["description"],
            severity=severity,
            params=item.get("params") or {},
        )

    if not rules:
        raise PolicyError("policy has no rules")
    return Policy(version=int(raw.get("version", 1)), rules=rules)