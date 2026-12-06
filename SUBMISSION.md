Problem 4 – AI Voice Agent Safety & Invariant Verification
Candidate Name: Aanchal Rathi
Institution & Roll Identifier: VIT Bhopal | 23BAI10110
GitHub Repository Link: https://github.com/AanchalRathi/yubi-challenge-problem4
Target Commit Hash: <SHA> (final commit differs only by this line)

## 1. Problem Definition
Audit every call of a collections-style voice agent (~100,000/day) against written policy, and prove its own guarantees. `policy.yaml` holds seven rules: AI disclosure (R1), no account details before verification (R2), no abuse (R3), no threats (R4), no unauthorised promises (R5), calling hours 08:00–19:00 (R6), distress escalated to a human within 2 turns (R7). Data is synthetic and labelled by construction: results measure the framework, not production accuracy.

## 2. Solution Approach with usecase
Use case: compliance review of a day of calls.
1. Reviewer edits `policy.yaml`; transcripts (turns plus events like `IDENTITY_VERIFIED`) are ingested once each.
2. Workers lease calls; deterministic Tier 1 checks return rule, turn and evidence; one verdict per call is stored.
3. A random sample of passed calls is reviewed independently; a Clopper-Pearson bound caps the miss rate. Invariants are checked and a JSON report written.

Trade-off: deterministic rules are cheap, reproducible, explainable, precise; an LLM judge adds recall but also cost, latency and non-determinism (future work).

## 3. User Interface Design
CLI: `python -m voiceaudit run` prints per-rule precision/recall, the audit bound and invariant OK/FAIL lines, writes JSON to `out/`, exits non-zero on failure. No GUI.

## 4. System Architecture & Technical Approach
- Formulation: a rule is a predicate over a call; a detector maps Call to Verdict; residual risk is the miss rate among passed calls, bounded by sampling.
- Python 3.11 standard library plus PyYAML; no ML needed (~1 call/s required, Tier 1 runs at thousands).
- Tier 1: regex lexicons with clause-aware negation, Unicode normalisation, leetspeak decoding, Hinglish patterns; R2 and R7 check event order.
- Store: SQLite (WAL), lease-based claiming, idempotent completion.

## 5. Invariants, Concurrency & Edge Conditions
Each invariant has a named test:
- I1 Each call_id is ingested once; replays are ignored (changed content is logged) and cannot inflate counts, which derive from stored rows.
- I2 No call is lost: status counts sum to calls ingested.
- I3 At most one verdict per call; 4 threads auditing 400 calls record exactly 400.
- I4 A crashing audit is never recorded as clean; after 3 attempts it is `failed`.
- I5 Thresholds and enabled rules come from policy, not code.

`BEGIN IMMEDIATE` transactions and expiring leases: at-least-once processing, idempotent completion.

Edge cases: hour boundaries 7/8/18/19; late disclosure; negation; Hinglish "nahi toh" ("or else"); obfuscated abuse; escalation at and past the window; poison and transient failures; Hypothesis random streams.

## 6. Empirical Benchmarks & Performance Metrics
Environment: Windows laptop, Python 3.11.6, one process; 2,000 synthetic calls per split. Throughput 1,000–2,500 calls/s including writes (need ~1.2/s).
- Generated dev (tuned phrasings): precision and recall 1.000 on every rule; sampled audit 0/300 missed, 95% upper bound 1.0%.
- Generated heldout (unseen phrasings): precision 1.000; recall 1.000 except R5 0.527 (one unseen phrasing); sampled audit 15/300 missed, upper bound 7.6%.
- Hand-written cases (small n): first set, which the fixes targeted: 6/16 caught (1 false alarm) before, 14/16 (none) after; fresh set (10 cases, written before the fixes): 3/6 before and after, no false alarms.
- Caveat: one AI assistant wrote the generator and Tier 1 and saw the fresh cases before the fixes; treat numbers as optimistic.

## 7. Trade-Off Analysis & Scalability Limits
- Precision over recall: no false alarms on look-alikes, but recall is vocabulary-bound; fixes did not transfer to new wording, hence the sampled audit.
- SQLite: simple, transactional, single-writer; `synchronous=NORMAL` trades a small power-loss risk for speed.
- Not built: Tier 2 classifier, Tier 3 LLM reviewer (reviewer here is ground truth; in production an LLM or human).
- At 10× (~12 calls/s) measured throughput leaves 80× headroom; first limits are availability (one node, one writer) and, if built, LLM review cost. Remedy: Postgres `FOR UPDATE SKIP LOCKED` or a partitioned queue, same lease logic; send the LLM only flagged and sampled calls.

## 8. AI Assistance Audit Log
Tool: Claude (claude.ai) for design, code, tests, docs; GitHub Actions to verify. Flawed outputs I diagnosed:
1. First `pyproject.toml` set `pythonpath` only for pytest; `python -m voiceaudit.generator` raised `ModuleNotFoundError`. Fix: build-system block, `pip install -e .`.
2. Tier 1 missed "I am going to kill myself" as distress and wrongly flagged "talk to a counsellor"; my hand-written cases exposed both; fixed with phrase classes and tests.
3. A chained command sequence committed a broken YAML file, turning CI red; fixed by a repair commit.
4. Class-level fixes did not generalise (fresh set unchanged); reported, not tuned away.
