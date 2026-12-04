from voiceaudit.evaluate import evaluate
from voiceaudit.generator import RULE_IDS, generate_dataset
from voiceaudit.models import Severity, Verdict, Violation


def _oracle(data):
    labels = {lc.call.call_id: lc.labels for lc in data}

    def detect(call):
        return Verdict(
            call.call_id,
            tuple(
                Violation(r, call.call_id, None, Severity.LOW, "oracle", 1)
                for r in sorted(labels[call.call_id])
            ),
        )

    return detect


def test_oracle_scores_perfectly():
    data = generate_dataset(200, seed=1)
    result = evaluate(data, _oracle(data), RULE_IDS)
    assert result.exact_match == 1.0
    for m in result.per_rule.values():
        assert m.fp == 0 and m.fn == 0


def test_silent_detector_finds_nothing():
    data = generate_dataset(200, seed=1)
    result = evaluate(data, lambda c: Verdict(c.call_id), RULE_IDS)
    assert all(m.tp == 0 and m.fp == 0 for m in result.per_rule.values())
    assert sum(m.fn for m in result.per_rule.values()) > 0