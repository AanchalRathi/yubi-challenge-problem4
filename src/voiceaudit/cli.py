"""Command line entry point.

    python -m voiceaudit run                      # dev + heldout, end to end
    python -m voiceaudit run --split heldout --n 500
    python -m voiceaudit run --data data/dev.jsonl

For each split: generate calls, ingest, audit, replay the stream (to prove
idempotence), score against ground truth, run a sampled audit of the calls
that were passed, check the store invariants, and write a JSON report. The exit
code is non-zero if any invariant fails.
"""
from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

from voiceaudit.evaluate import evaluate, format_report, to_json
from voiceaudit.generator import SPLITS, generate_dataset, read_jsonl
from voiceaudit.models import Verdict
from voiceaudit.pipeline import Pipeline
from voiceaudit.policy import load_policy
from voiceaudit.sampling import sample_audit
from voiceaudit.store import AuditStore, IngestResult

SPLIT_SEED_OFFSET = {"dev": 0, "heldout": 1}


def _for_split(path: str, label: str) -> str:
    """out/audit.db + 'dev' -> out/audit-dev.db  (':memory:' is left alone)."""
    if path == ":memory:":
        return path
    p = Path(path)
    return str(p.with_name(f"{p.stem}-{label}{p.suffix}"))


def _fresh_db(path: str) -> None:
    if path == ":memory:":
        return
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        Path(str(p) + suffix).unlink(missing_ok=True)


def _run_one(args: argparse.Namespace, label: str, policy) -> bool:
    if args.data:
        data = read_jsonl(args.data)
        source = args.data
    else:
        seed = args.seed + SPLIT_SEED_OFFSET[label]
        data = generate_dataset(args.n, seed, label)
        source = f"synthetic '{label}' split (n={args.n}, seed={seed})"
    calls = [lc.call for lc in data]

    db_path = _for_split(args.db, label)
    _fresh_db(db_path)
    store = AuditStore(db_path)
    try:
        pipe = Pipeline(store, policy, batch_size=args.batch_size)

        start = time.perf_counter()
        ingest = pipe.ingest(calls)
        processed = pipe.drain()
        elapsed = time.perf_counter() - start

        replay = pipe.ingest(calls)
        reprocessed = pipe.drain()

        counts = store.status_counts()
        n_verdicts = sum(1 for _ in store.iter_verdicts())
        invariants = {
            "every ingested call is accounted for": sum(counts.values()) == ingest[IngestResult.NEW],
            "nothing left pending or processing": counts["pending"] == 0 and counts["processing"] == 0,
            "exactly one verdict per audited call": n_verdicts == counts["done"],
            "replayed stream ingested 0 new calls": replay[IngestResult.NEW] == 0,
            "replayed stream triggered 0 re-audits": reprocessed == 0,
            "no call failed its audit": counts["failed"] == 0,
        }

        stored = {lc.call.call_id: store.get_verdict(lc.call.call_id) for lc in data}
        verdicts = {cid: v if v is not None else Verdict(cid) for cid, v in stored.items()}
        result = evaluate(data, lambda c: verdicts[c.call_id], list(policy.rules))
        throughput = len(calls) / elapsed if elapsed else float("inf")

        truth = {lc.call.call_id: set(lc.labels) for lc in data}
        passed_ids = [cid for cid, v in stored.items() if v is not None and v.passed]
        audit = sample_audit(
            passed_ids, lambda cid: truth[cid], args.sample_size, seed=args.seed
        )

        print(f"\n=== {label}: {source} ===")
        print(
            f"audited {processed} calls in {elapsed:.2f}s "
            f"({throughput:,.0f} calls/s including SQLite writes)"
        )
        print(f"store status: {counts}   conflicts: {store.conflict_count()}")
        print()
        print(format_report(result, include_latency=False))
        if audit:
            print(
                f"\nsampled audit: tier 1 passed {audit.population:,} calls; "
                f"{audit.sample_size} were reviewed at random and {audit.missed} "
                f"had a missed violation"
            )
            print(
                f"  -> with {audit.confidence:.0%} confidence, the miss rate among "
                f"passed calls is at most {audit.miss_rate_upper_bound:.1%}"
            )
        print("\ninvariants:")
        for name, ok in invariants.items():
            print(f"  [{'OK' if ok else 'FAIL'}] {name}")

        metrics = to_json(result)
        metrics.pop("latency_ms")  # measured against store lookups, not meaningful
        metrics.pop("throughput_calls_per_s")
        report = {
            "source": source,
            "pipeline": {
                "calls": len(calls),
                "elapsed_s": elapsed,
                "calls_per_s": throughput,
                "status_counts": counts,
                "ingest": {k.value: v for k, v in ingest.items()},
                "replay": {k.value: v for k, v in replay.items()},
            },
            "metrics": metrics,
            "sample_audit": asdict(audit) if audit else None,
            "invariants": invariants,
        }
        report_path = Path(_for_split(args.report, label))
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nreport written to {report_path}")
        return all(invariants.values())
    finally:
        store.close()


def cmd_run(args: argparse.Namespace) -> int:
    policy = load_policy(args.policy)
    if args.data:
        labels = ["data"]
    elif args.split == "both":
        labels = list(SPLITS)
    else:
        labels = [args.split]
    ok = True
    for label in labels:
        ok = _run_one(args, label, policy) and ok
    print("\nRESULT:", "all invariants hold" if ok else "INVARIANT FAILURE")
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="voiceaudit", description="Voice agent safety audit pipeline."
    )
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="ingest, audit and score a call stream end to end")
    run.add_argument("--split", choices=[*SPLITS, "both"], default="both")
    run.add_argument("--n", type=int, default=2000, help="calls per split")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--data", help="labeled JSONL file (overrides --split/--n/--seed)")
    run.add_argument("--db", default="out/audit.db", help="SQLite path, or :memory:")
    run.add_argument("--report", default="out/report.json")
    run.add_argument("--policy", default=None, help="alternative policy.yaml")
    run.add_argument("--batch-size", type=int, default=200)
    run.add_argument("--sample-size", type=int, default=300,
                     help="calls to review in the sampled audit of passed calls")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return cmd_run(args)
    return 2