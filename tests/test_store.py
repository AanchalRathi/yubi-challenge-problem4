import threading

import pytest

from voiceaudit.models import Call, Severity, Speaker, Turn, Verdict, Violation
from voiceaudit.store import AuditStore, IngestResult


def make_call(call_id, text="Hi, I am an AI assistant.", hour=10):
    return Call(call_id, hour, (Turn(0, Speaker.AGENT, text),))


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def test_replay_and_conflict_handling():
    store = AuditStore()
    a = make_call("a")
    changed = make_call("a", text="Different text.")
    assert store.ingest_many([a])[IngestResult.NEW] == 1
    assert store.ingest_many([a])[IngestResult.DUPLICATE] == 1
    assert store.ingest_many([changed])[IngestResult.CONFLICT] == 1
    assert store.conflict_count() == 1
    assert store.status_counts()["pending"] == 1
    assert store.claim(5) == [a]  # the original content is kept


def test_duplicates_inside_one_batch_are_ignored():
    store = AuditStore()
    result = store.ingest_many([make_call("a"), make_call("a"), make_call("b")])
    assert result[IngestResult.NEW] == 2
    assert result[IngestResult.DUPLICATE] == 1


def test_each_call_is_claimed_once():
    store = AuditStore()
    store.ingest_many([make_call(f"c{i}") for i in range(5)])
    first = store.claim(3)
    second = store.claim(3)
    assert len(first) == 3 and len(second) == 2
    assert {c.call_id for c in first}.isdisjoint({c.call_id for c in second})
    assert store.claim(3) == []


def test_expired_lease_is_reclaimed_and_completion_is_idempotent():
    clock = FakeClock()
    store = AuditStore(clock=clock)
    store.ingest_many([make_call("a")])
    assert [c.call_id for c in store.claim(10, 30)] == ["a"]
    assert store.claim(10, 30) == []  # still leased by the first worker
    clock.advance(31)  # that worker "crashed"
    assert [c.call_id for c in store.claim(10, 30)] == ["a"]
    assert store.complete_many([Verdict("a")]) == 1
    assert store.complete_many([Verdict("a")]) == 0
    assert store.status_counts()["done"] == 1


def test_complete_is_idempotent_and_counts_are_not_inflated():
    store = AuditStore()
    store.ingest_many([make_call("a")])
    store.claim(1)
    v = Verdict("a", (Violation("R4_THREATS", "a", 0, Severity.CRITICAL, "x", 1),))
    assert store.complete_many([v, v]) == 1
    assert store.complete_many([v]) == 0
    assert store.violation_counts() == {"R4_THREATS": 1}
    assert store.get_verdict("a") == v


def test_completing_an_unknown_call_raises():
    with pytest.raises(KeyError):
        AuditStore().complete_many([Verdict("ghost")])


def test_crash_loop_ends_failed_never_clean():
    clock = FakeClock()
    store = AuditStore(clock=clock, max_attempts=2)
    store.ingest_many([make_call("a")])
    for _ in range(2):
        assert len(store.claim(10, 30)) == 1
        clock.advance(31)  # worker dies without reporting
    assert store.claim(10, 30) == []
    counts = store.status_counts()
    assert counts["failed"] == 1 and counts["done"] == 0
    assert store.get_verdict("a") is None


def test_fail_retries_then_gives_up():
    store = AuditStore(max_attempts=2)
    store.ingest_many([make_call("a")])
    store.claim(1)
    assert store.fail("a", "boom") == "pending"
    store.claim(1)
    assert store.fail("a", "boom") == "failed"
    assert store.failed_calls() == [("a", "boom")]


def test_state_survives_reopening_the_database(tmp_path):
    path = tmp_path / "audit.db"
    first = AuditStore(path)
    first.ingest_many([make_call("a")])
    first.close()
    second = AuditStore(path)
    assert [c.call_id for c in second.claim(5)] == ["a"]
    second.close()


def test_concurrent_workers_never_double_record(tmp_path):
    path = tmp_path / "audit.db"
    seed = AuditStore(path)
    seed.ingest_many(make_call(f"c{i}") for i in range(400))
    seed.close()

    recorded = []

    def worker():
        store = AuditStore(path)
        try:
            n = 0
            while True:
                batch = store.claim(20)
                if not batch:
                    break
                n += store.complete_many(Verdict(c.call_id) for c in batch)
            recorded.append(n)
        finally:
            store.close()

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    check = AuditStore(path)
    assert sum(recorded) == 400
    assert check.status_counts()["done"] == 400
    check.close()