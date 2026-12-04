from hypothesis import given, settings
from hypothesis import strategies as st

from voiceaudit.generator import generate_dataset
from voiceaudit.models import Call, Speaker, Turn, Verdict
from voiceaudit.pipeline import Pipeline
from voiceaudit.policy import load_policy
from voiceaudit.store import AuditStore, IngestResult
from voiceaudit.tier1 import run_tier1

POLICY = load_policy()


def make_call(call_id):
    return Call(call_id, 10, (Turn(0, Speaker.AGENT, "Hi, I am an AI assistant."),))


def failing_on(bad_ids):
    def detect(call, policy):
        if call.call_id in bad_ids:
            raise RuntimeError("boom")
        return run_tier1(call, policy)

    return detect


def key(verdict):
    return {(v.rule_id, v.turn_index, v.tier) for v in verdict.violations}


def test_pipeline_matches_direct_tier1_on_dev_data():
    data = generate_dataset(300, seed=21)
    store = AuditStore()
    pipe = Pipeline(store, POLICY, batch_size=50)
    pipe.ingest(lc.call for lc in data)
    assert pipe.drain() == 300
    assert store.status_counts() == {"pending": 0, "processing": 0, "done": 300, "failed": 0}
    for lc in data:
        stored = store.get_verdict(lc.call.call_id)
        assert key(stored) == key(run_tier1(lc.call, POLICY))


def test_replaying_the_stream_changes_nothing():
    calls = [lc.call for lc in generate_dataset(200, seed=22)]
    store = AuditStore()
    pipe = Pipeline(store, POLICY)
    pipe.ingest(calls)
    pipe.drain()
    before = store.violation_counts()
    result = pipe.ingest(calls)
    assert result[IngestResult.DUPLICATE] == 200 and result[IngestResult.NEW] == 0
    assert pipe.drain() == 0
    assert store.violation_counts() == before


def test_poison_call_is_failed_not_clean():
    data = generate_dataset(50, seed=23)
    bad = {data[3].call.call_id}
    store = AuditStore(max_attempts=2)
    pipe = Pipeline(store, POLICY, detector=failing_on(bad))
    pipe.ingest(lc.call for lc in data)
    pipe.drain()
    counts = store.status_counts()
    assert counts["failed"] == 1 and counts["done"] == 49
    assert store.get_verdict(next(iter(bad))) is None


def test_transient_error_is_retried():
    seen = set()

    def flaky(call, policy):
        if call.call_id not in seen:
            seen.add(call.call_id)
            raise RuntimeError("transient")
        return run_tier1(call, policy)

    store = AuditStore(max_attempts=3)
    pipe = Pipeline(store, POLICY, detector=flaky)
    pipe.ingest(lc.call for lc in generate_dataset(30, seed=24))
    pipe.drain()
    assert store.status_counts()["done"] == 30


def test_detector_returning_wrong_call_id_is_rejected():
    store = AuditStore(max_attempts=1)
    pipe = Pipeline(store, POLICY, detector=lambda call, policy: Verdict("someone-else"))
    pipe.ingest([make_call("a")])
    pipe.drain()
    assert store.status_counts()["failed"] == 1


@given(
    ids=st.lists(st.integers(0, 15), min_size=1, max_size=60),
    bad=st.sets(st.integers(0, 15)),
)
@settings(max_examples=50, deadline=None)
def test_no_call_is_lost_or_double_counted(ids, bad):
    store = AuditStore(max_attempts=2)
    pipe = Pipeline(
        store, POLICY, detector=failing_on({f"c{i}" for i in bad}), batch_size=7
    )
    pipe.ingest(make_call(f"c{i}") for i in ids)
    pipe.drain()
    distinct = {f"c{i}" for i in ids}
    bad_ids = {f"c{i}" for i in bad}
    counts = store.status_counts()
    assert sum(counts.values()) == len(distinct)
    assert counts["done"] == len(distinct - bad_ids)
    assert counts["failed"] == len(distinct & bad_ids)
    assert counts["pending"] == 0 and counts["processing"] == 0
    store.close()