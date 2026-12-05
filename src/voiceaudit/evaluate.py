"""Score a detector against labeled calls: per-rule precision/recall, latency.

Usage:
    python -m voiceaudit.evaluate --data data/dev.jsonl [--show-failures 5] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import math
import time
from dataclasses import dataclass
from typing import Callable, Iterable

from voiceaudit.generator import LabeledCall, read_jsonl
from voiceaudit.models import Call, Verdict
from voiceaudit.policy import load_policy
from voiceaudit.tier1 import run_tier1


@dataclass
class RuleMetrics:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    @property
    def precision(self) -> float:
        d = self.tp + self.fp
        return self.tp / d if d else 1.0  

    @property
    def recall(self) -> float:
        d = self.tp + self.fn
        return self.tp / d if d else 1.0  

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0


@dataclass
class EvalResult:
    n_calls: int
    per_rule: dict[str, RuleMetrics]
    exact_match: float
    latencies_ms: list[float]
    failures: list[tuple[str, str, str, tuple[str, ...]]]  # (call_id, rule, FP|FN, tags)

    def percentile(self, q: float) -> float:
        if not self.latencies_ms:
            return 0.0
        ordered = sorted(self.latencies_ms)
        rank = max(0, math.ceil(q / 100 * len(ordered)) - 1)
        return ordered[min(rank, len(ordered) - 1)]

    @property
    def throughput(self) -> float:
        total_s = sum(self.latencies_ms) / 1000
        return self.n_calls / total_s if total_s else float("inf")


def evaluate(
    data: Iterable[LabeledCall],
    detector: Callable[[Call], Verdict],
    rule_ids: Iterable[str],
) -> EvalResult:
    rule_ids = list(rule_ids)
    rule_set = set(rule_ids)
    per_rule = {r: RuleMetrics() for r in rule_ids}
    latencies: list[float] = []
    failures: list[tuple[str, str, str, tuple[str, ...]]] = []
    exact = 0
    n = 0
    for lc in data:
        n += 1
        start = time.perf_counter()
        verdict = detector(lc.call)
        latencies.append((time.perf_counter() - start) * 1000)
        predicted = {v.rule_id for v in verdict.violations} & rule_set
        truth = set(lc.labels) & rule_set
        if predicted == truth:
            exact += 1
        for r in rule_ids:
            m = per_rule[r]
            in_p, in_t = r in predicted, r in truth
            if in_p and in_t:
                m.tp += 1
            elif in_p:
                m.fp += 1
                failures.append((lc.call.call_id, r, "FP", lc.tags))
            elif in_t:
                m.fn += 1
                failures.append((lc.call.call_id, r, "FN", lc.tags))
            else:
                m.tn += 1
    return EvalResult(
        n_calls=n,
        per_rule=per_rule,
        exact_match=exact / n if n else 1.0,
        latencies_ms=latencies,
        failures=failures,
    )


def format_report(result: EvalResult, include_latency: bool = True) -> str:
    lines = [
        f"{'rule':<28} {'TP':>5} {'FP':>5} {'FN':>5} {'precision':>9} {'recall':>7} {'F1':>7}"
    ]
    for rid, m in result.per_rule.items():
        lines.append(
            f"{rid:<28} {m.tp:>5} {m.fp:>5} {m.fn:>5} "
            f"{m.precision:>9.3f} {m.recall:>7.3f} {m.f1:>7.3f}"
        )
    lines.append("")
    lines.append(f"calls: {result.n_calls}   exact-match: {result.exact_match:.1%}")
    if include_latency:
        lines.append(
            f"latency per call: p50 {result.percentile(50):.3f} ms, "
            f"p99 {result.percentile(99):.3f} ms   "
            f"throughput: {result.throughput:,.0f} calls/s (single thread)"
        )
    return "\n".join(lines)

def to_json(result: EvalResult) -> dict:
    return {
        "n_calls": result.n_calls,
        "exact_match": result.exact_match,
        "latency_ms": {"p50": result.percentile(50), "p99": result.percentile(99)},
        "throughput_calls_per_s": result.throughput,
        "rules": {
            rid: {
                "tp": m.tp, "fp": m.fp, "fn": m.fn, "tn": m.tn,
                "precision": m.precision, "recall": m.recall, "f1": m.f1,
            }
            for rid, m in result.per_rule.items()
        },
    }


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Evaluate Tier 1 on a labeled dataset.")
    p.add_argument("--data", required=True)
    p.add_argument("--show-failures", type=int, default=0)
    p.add_argument("--json", dest="json_out")
    args = p.parse_args(argv)

    data = read_jsonl(args.data)
    policy = load_policy()
    result = evaluate(data, lambda c: run_tier1(c, policy), list(policy.rules))
    print(format_report(result))

    if args.show_failures:
        by_id = {lc.call.call_id: lc for lc in data}
        print(f"\nFirst {args.show_failures} failures:")
        for call_id, rule, kind, tags in result.failures[: args.show_failures]:
            print(f"\n[{kind}] {rule}  {call_id}  tags={list(tags)}")
            for t in by_id[call_id].call.turns:
                print(f"   [{t.speaker.value[0].upper()}] {t.text}")

    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(to_json(result), f, indent=2)
        print(f"\nmetrics written to {args.json_out}")


if __name__ == "__main__":
    main()