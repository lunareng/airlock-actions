#!/usr/bin/env python3
"""Tests for review/rerun.py: a review re-runs the push-time job only when the verdicts differ. Run: python3 test/review/test_rerun.py"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "review"))

# A review re-runs the push-time job when its verdict differs, so the PR keeps one row per check (autonomy#157).
from rerun import job_named, latest_run, other_event, rerun_plan  # noqa: E402
runs = [
    {"id": 1, "event": "pull_request", "created_at": "2026-10-28T00:47:00Z", "status": "completed"},
    {"id": 3, "event": "pull_request_review", "created_at": "2026-10-29T13:28:00Z", "status": "in_progress"},
    {"id": 2, "event": "pull_request", "created_at": "2026-10-28T09:00:00Z", "status": "completed"},
]
assert latest_run(runs)["id"] == 2, "the newest pull_request run, never a review run"
assert latest_run([runs[1]]) is None and latest_run([]) is None
assert latest_run(runs, "pull_request_review")["id"] == 3, "from a push, the review's row is the other one (airlock-actions#40)"
assert other_event("pull_request") == "pull_request_review" and other_event("pull_request_review") == "pull_request"
assert other_event(None) == "pull_request", "without an event, the behaviour it always had"
jobs = [{"id": 10, "name": "claude-review", "conclusion": "failure"}, {"id": 11, "name": "claude-security-review", "conclusion": "success"}]
assert job_named(jobs, "claude-review")["id"] == 10 and job_named(jobs, "autonomy-gate") is None
done = {"id": 2, "status": "completed"}
red, green = {"id": 9, "conclusion": "failure"}, {"id": 9, "conclusion": "success"}
assert rerun_plan(True, done, red)[0] == "rerun", "an approval re-runs the push-time failure that should now pass"
assert rerun_plan(False, done, green)[0] == "rerun", "a dismissal re-runs the push-time pass that should now fail"
assert rerun_plan(True, done, green)[0] == "none", "agreeing rows: nothing to re-run"
assert rerun_plan(True, {**done, "run_attempt": 2}, red)[0] == "rerun"
assert rerun_plan(True, {**done, "run_attempt": 3}, red)[0] == "none", "two rows that never agree stop re-running each other"
assert rerun_plan(False, done, red)[0] == "none", "a COMMENTED review on an unapproved PR re-runs nothing"
assert rerun_plan(True, done, {"id": 9, "conclusion": "cancelled"})[0] == "rerun", "a cancelled push-time job is not a pass"
assert rerun_plan(True, done, {"id": 9, "conclusion": "skipped"})[0] == "none", "a skipped job (a draft) stays skipped"

_r = subprocess.run([sys.executable, "-I", str(ROOT / "review" / "rerun.py"), "--job", "x"], capture_output=True, text=True)
assert _r.returncode == 2 and "--passed is required" in _r.stderr, "only --wait-only goes without a verdict"
assert rerun_plan(True, None, None)[0] == "none", "no pull_request run: this run's own verdict is the only one"
assert rerun_plan(True, done, None)[0] == "none"
assert rerun_plan(True, {"id": 2, "status": "in_progress"}, None)[0] == "wait", "a push-time run still going is waited for"
print("ok  review re-runs the push-time job only when the verdicts differ")
