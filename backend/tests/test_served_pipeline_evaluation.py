"""The served-pipeline benchmark runs end to end and reports per-run metrics (NRM-08)."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def test_served_pipeline_benchmark_smoke(tmp_path):
    out = tmp_path / "report.json"
    proc = subprocess.run(
        [sys.executable, "-I", str(ROOT / "evaluation" / "evaluate_served_pipeline.py"),
         "--split", "test.jsonl", "--limit", "40", "--out", str(out)],
        capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    report = json.loads(out.read_text())
    assert report["records"] == 40
    assert "SYNTHETIC" in report["scope"]
    for run in report["runs"]:
        assert run["scored"] + sum(run["rejected_by_pipeline"].values()) == 40
        m = run["positive_is_review_or_block"]
        assert m["tp"] + m["fp"] + m["tn"] + m["fn"] == run["scored"]
        assert set(run["decisions"]) <= {"ALLOW", "REVIEW", "BLOCK", "QUARANTINE"}
