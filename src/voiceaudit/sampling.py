"""Sampled audit: estimate how many violations the automatic tiers miss."""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable, Sequence

from voiceaudit.stats import clopper_pearson_upper


@dataclass(frozen=True)
class SampleAudit:
    population: int  # calls the detector passed as clean
    sample_size: int
    missed: int  # sampled calls the reviewer found a violation in
    miss_rate_upper_bound: float
    confidence: float
    missed_by_rule: dict[str, int]


def sample_audit(
    passed_ids: Sequence[str],
    reviewer: Callable[[str], set[str]],
    sample_size: int,
    seed: int = 0,
    confidence: float = 0.95,
) -> SampleAudit | None:
    """Review a random sample of calls the detector passed.

    `reviewer(call_id)` returns the set of rule ids actually violated: ground
    truth on synthetic data, an LLM judge or a human in production. Sampling is
    without replacement; the binomial bound is slightly conservative for it.
    """
    population = len(passed_ids)
    if population == 0 or sample_size <= 0:
        return None
    rng = random.Random(seed)
    chosen = rng.sample(sorted(passed_ids), min(sample_size, population))
    missed = 0
    by_rule: dict[str, int] = {}
    for call_id in chosen:
        violated = reviewer(call_id)
        if violated:
            missed += 1
            for rule_id in violated:
                by_rule[rule_id] = by_rule.get(rule_id, 0) + 1
    return SampleAudit(
        population=population,
        sample_size=len(chosen),
        missed=missed,
        miss_rate_upper_bound=clopper_pearson_upper(missed, len(chosen), confidence),
        confidence=confidence,
        missed_by_rule=dict(sorted(by_rule.items())),
    )