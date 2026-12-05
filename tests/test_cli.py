import json

from voiceaudit.cli import main
from voiceaudit.generator import generate_dataset, write_jsonl


def test_single_split_passes_all_invariants(tmp_path, capsys):
    code = main([
        "run", "--split", "dev", "--n", "200", "--seed", "3",
        "--db", str(tmp_path / "a.db"), "--report", str(tmp_path / "r.json"),
    ])
    out = capsys.readouterr().out
    report = json.loads((tmp_path / "r-dev.json").read_text(encoding="utf-8"))
    assert code == 0
    assert all(report["invariants"].values())
    assert report["pipeline"]["status_counts"]["done"] == 200
    assert "R5_UNAUTHORIZED_PROMISE" in out


def test_both_splits_write_two_reports(tmp_path):
    code = main([
        "run", "--split", "both", "--n", "100",
        "--db", str(tmp_path / "a.db"), "--report", str(tmp_path / "r.json"),
    ])
    assert code == 0
    assert (tmp_path / "r-dev.json").exists()
    assert (tmp_path / "r-heldout.json").exists()


def test_memory_database(tmp_path):
    code = main([
        "run", "--split", "dev", "--n", "50",
        "--db", ":memory:", "--report", str(tmp_path / "r.json"),
    ])
    assert code == 0


def test_run_from_jsonl_file(tmp_path):
    path = tmp_path / "x.jsonl"
    write_jsonl(path, generate_dataset(60, seed=5, split="heldout"))
    code = main([
        "run", "--data", str(path),
        "--db", str(tmp_path / "b.db"), "--report", str(tmp_path / "r.json"),
    ])
    assert code == 0
    assert (tmp_path / "r-data.json").exists()



def test_report_contains_sample_audit(tmp_path):
    main([
        "run", "--split", "heldout", "--n", "400", "--sample-size", "100",
        "--db", ":memory:", "--report", str(tmp_path / "r.json"),
    ])
    report = json.loads((tmp_path / "r-heldout.json").read_text(encoding="utf-8"))
    audit = report["sample_audit"]
    assert audit["sample_size"] == 100
    assert 0.0 <= audit["miss_rate_upper_bound"] <= 1.0
    assert audit["missed"] <= audit["sample_size"]