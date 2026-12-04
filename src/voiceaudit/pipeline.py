"""Orchestration: ingest -> claim -> detect -> record.

The detector is any function (Call, Policy) -> Verdict. Today that is Tier 1;
later tiers are composed behind the same signature.
"""
from __future__ import annotations

from typing import Callable, Iterable

from voiceaudit.models import Call, Verdict
from voiceaudit.policy import Policy
from voiceaudit.store import AuditStore, IngestResult
from voiceaudit.tier1 import run_tier1

Detector = Callable[[Call, Policy], Verdict]


class Pipeline:
    def __init__(
        self,
        store: AuditStore,
        policy: Policy,
        detector: Detector = run_tier1,
        *,
        batch_size: int = 200,
        lease_seconds: float = 30.0,
    ) -> None:
        self.store = store
        self.policy = policy
        self.detector = detector
        self.batch_size = batch_size
        self.lease_seconds = lease_seconds

    def ingest(self, calls: Iterable[Call]) -> dict[IngestResult, int]:
        return self.store.ingest_many(calls)

    def process_batch(self) -> int:
        """Claim, audit and record one batch. Returns the number of calls claimed."""
        claimed = self.store.claim(self.batch_size, self.lease_seconds)
        verdicts: list[Verdict] = []
        errors: list[tuple[str, str]] = []
        for call in claimed:
            try:
                verdict = self.detector(call, self.policy)
                if verdict.call_id != call.call_id:
                    raise ValueError(
                        f"detector returned verdict for {verdict.call_id!r}, "
                        f"expected {call.call_id!r}"
                    )
                verdicts.append(verdict)
            except Exception as exc:  # one bad call must not stop the batch
                errors.append((call.call_id, f"{type(exc).__name__}: {exc}"))
        self.store.complete_many(verdicts)
        for call_id, message in errors:
            self.store.fail(call_id, message)
        return len(claimed)

    def drain(self) -> int:
        """Process until nothing is claimable. Returns total claims made."""
        total = 0
        while True:
            n = self.process_batch()
            if n == 0:
                return total
            total += n