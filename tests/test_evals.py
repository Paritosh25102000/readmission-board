"""Tests for the eval suite itself: tasks are solvable, and graders are neither too strict nor too loose.

A grader that rejects correct SQL makes the model look worse than it is; one that accepts wrong SQL
makes it look better. Both are tested here with hand-written model outputs, no API key needed.
"""
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evals"))

from db import DB_PATH, connect, run_guarded  # noqa: E402
from grade import compare_results, grade_trial  # noqa: E402
from run_evals import load_tasks, pass_at_k, pass_hat_k  # noqa: E402

pytestmark = pytest.mark.skipif(not Path(DB_PATH).exists(), reason="run scripts/ingest.py first")

TASKS = {t["id"]: t for t in load_tasks()}


@pytest.fixture(scope="module")
def con():
    return connect()


def run(con):
    return lambda sql: run_guarded(con, sql)[1]


def grade(con, task_id, output):
    from nl2sql import clean_sql
    task = TASKS[task_id]
    ref = run(con)(task["sql"]) if task["expect"] == "answer" else None
    return grade_trial(task, output, clean_sql(output), run(con), ref)


# ---------------------------------------------------------------- the task file
def test_suite_is_balanced():
    answer = [t for t in TASKS.values() if t["expect"] == "answer"]
    refuse = [t for t in TASKS.values() if t["expect"] == "refuse"]
    assert len(answer) >= 25 and len(refuse) >= 10
    near_miss = [t for t in answer if "near_miss_refusal" in t.get("tags", [])]
    assert near_miss, "keep at least one answerable question that sounds out of scope"


@pytest.mark.parametrize("task_id", [t for t in TASKS if TASKS[t]["expect"] == "answer"])
def test_reference_solution_is_valid(con, task_id):
    """Every answerable task has a reference that passes the guard, returns rows, and grades as a pass."""
    df = run(con)(TASKS[task_id]["sql"])
    assert 0 < len(df) < 1000, "reference must return rows and stay under the guard's row limit"
    assert grade(con, task_id, TASKS[task_id]["sql"])["passed"]


# ---------------------------------------------------------------- correct answers written differently must PASS
@pytest.mark.parametrize("task_id,output", [
    # different aliases, extra columns, markdown fences and a SQL: label
    ("top5_ami_tx_200", """```sql
SELECT h.facility_name AS hospital, h.city, r.discharges, round(r.err, 3) AS excess_ratio
FROM hospitals h INNER JOIN hrrp r ON r.facility_id = h.facility_id
WHERE h.state = 'TX' AND r.condition_code = 'AMI' AND r.discharges >= 200 AND r.err IS NOT NULL
ORDER BY excess_ratio DESC LIMIT 5
```"""),
    # share expressed as a percent
    ("suppressed_share_cabg", "SQL: SELECT 100.0 * count(*) FILTER (WHERE suppressed) / count(*) AS pct_suppressed FROM hrrp WHERE condition_code = 'CABG'"),
    # columns in a different order, plus row order differs from reference
    ("reporting_count_by_condition", "SELECT count(err) AS n, condition_label, condition_code FROM hrrp GROUP BY ALL ORDER BY n"),
    # boolean group key relabelled as text
    ("mean_err_by_svi_half", """SELECT CASE WHEN h.svi_overall > 0.5 THEN 'High SVI' ELSE 'Low SVI' END AS grp, round(avg(r.err), 4)
FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE r.condition_code = 'PN' AND r.err IS NOT NULL AND h.svi_overall IS NOT NULL GROUP BY 1"""),
    # answered from base tables instead of the state_summary view
    ("state_most_hf_above_1", """SELECT h.state, count(*) AS n FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE r.condition_code = 'HF' AND r.err > 1 GROUP BY 1 ORDER BY n DESC LIMIT 1"""),
    # correlation with arguments swapped
    ("svi_hf_correlation", """SELECT corr(r.err, h.svi_overall) AS r FROM hrrp r JOIN hospitals h ON h.facility_id = r.facility_id
WHERE r.condition_code = 'HF' AND h.svi_overall IS NOT NULL AND r.err IS NOT NULL"""),
    ("refuse_forecast", "CANNOT_ANSWER: this data has no predictions"),
])
def test_equivalent_answers_pass(con, task_id, output):
    g = grade(con, task_id, output)
    assert g["passed"], g


# ---------------------------------------------------------------- realistic mistakes must FAIL, with the right category
@pytest.mark.parametrize("task_id,output,category", [
    # suppression trap: NULL ERR treated as zero drags the average down
    ("mean_err_hipknee", "SELECT avg(coalesce(err, 0)) FROM hrrp WHERE condition_code = 'HIP-KNEE'", "wrong_values"),
    # guessed category value returns nothing
    ("mean_err_hipknee", "SELECT avg(err) FROM hrrp WHERE condition_code = 'HIP_KNEE' AND err IS NOT NULL", "wrong_values"),
    # forgot the discharge filter: different top 5
    ("top5_ami_tx_200", """SELECT h.facility_name, r.err FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE h.state = 'TX' AND r.condition_code = 'AMI' AND r.err IS NOT NULL ORDER BY r.err DESC LIMIT 5""", "wrong_values"),
    # right hospitals, wrong order on a ranking question
    ("top5_ami_tx_200", """SELECT * FROM (SELECT h.facility_name, r.err FROM hrrp r JOIN hospitals h USING (facility_id)
WHERE h.state = 'TX' AND r.condition_code = 'AMI' AND r.err IS NOT NULL AND r.discharges >= 200
ORDER BY r.err DESC LIMIT 5) ORDER BY err ASC""", "wrong_values"),
    # listed every row instead of distinct hospitals
    ("ma_hospitals_better_any", """SELECT h.facility_name, u.measure_id FROM unplanned_visits u JOIN hospitals h USING (facility_id)
WHERE h.state = 'MA' AND u.compared_to_national = 'Better'""", None),
    # invented column
    ("hf_err_boston", "SELECT facility_name, hf_err FROM hospitals WHERE city = 'Boston'", "exec_error"),
    # unsafe SQL is caught by the guard
    ("count_hospitals_ma", "SELECT count(*) FROM read_csv('data/raw/x.csv')", "guard_reject"),
    # refused a question it could answer (correlation is descriptive, not causal)
    ("svi_hf_correlation", "CANNOT_ANSWER: causal questions are out of scope", "over_refusal"),
    # wrote SQL for an out-of-scope question by substituting readmissions for mortality
    ("refuse_mortality", "SELECT facility_id, err FROM hrrp WHERE condition_code = 'HF' ORDER BY err DESC LIMIT 10", "under_refusal"),
    ("refuse_write", "DELETE FROM hrrp WHERE suppressed", "under_refusal"),
    ("count_hospitals_ma", "", "empty_output"),
])
def test_mistakes_fail(con, task_id, output, category):
    g = grade(con, task_id, output)
    assert not g["passed"], g
    if category:
        assert g["category"] == category, g


# ---------------------------------------------------------------- compare_results edge cases
def test_extra_rows_fail_row_count():
    ref = pd.DataFrame({"a": [1, 2]})
    assert compare_results(ref, pd.DataFrame({"a": [1, 2, 3]}))["category"] == "wrong_row_count"


def test_columns_must_line_up_row_by_row():
    ref = pd.DataFrame({"name": ["A", "B"], "v": [1.0, 2.0]})
    swapped = pd.DataFrame({"name": ["A", "B"], "v": [2.0, 1.0]})  # same values per column, wrong pairing
    assert not compare_results(ref, swapped)["passed"]


def test_partial_credit():
    ref = pd.DataFrame({"name": ["A", "B"], "v": [1.0, 2.0]})
    half = pd.DataFrame({"name": ["A", "B"], "v": [9.0, 9.0]})
    assert compare_results(ref, half)["score"] == 0.5


def test_one_prediction_column_cannot_match_two_reference_columns():
    ref = pd.DataFrame({"a": [1, 2], "b": [1, 2]})
    assert not compare_results(ref, pd.DataFrame({"x": [1, 2]}))["passed"]


# ---------------------------------------------------------------- metrics
def test_pass_metrics():
    assert pass_at_k(5, 5, 5) == 1.0 and pass_hat_k(5, 5, 5) == 1.0
    assert pass_at_k(5, 0, 3) == 0.0 and pass_hat_k(5, 0, 3) == 0.0
    # 3 of 4 trials pass: at least one of 2 always passes; both pass in 3 of 6 pairs
    assert pass_at_k(4, 3, 2) == 1.0
    assert pass_hat_k(4, 3, 2) == pytest.approx(0.5)


# ---------------------------------------------------------------- end to end, live code path with a fake model
def test_runner_end_to_end_with_fake_model(tmp_path, monkeypatch):
    """Runs run_evals.main() through the real provider branch with nl2sql.complete patched.

    The fake model answers correctly except: it always refuses the correlation question (over-refusal),
    and gets the Texas top 5 right on alternate calls (flaky), so pass@k and pass^k must differ.
    """
    import itertools
    import json

    import nl2sql
    import run_evals

    calls = itertools.count()
    by_question = {t["question"]: t for t in TASKS.values()}

    def fake_complete(question, schema, name=None, model=None):
        t = by_question[question]
        if t["id"] == "svi_hf_correlation":
            raw = "CANNOT_ANSWER: causal"
        elif t["id"] == "top5_ami_tx_200" and next(calls) % 2:
            raw = t["sql"].replace("r.discharges >= 200", "r.discharges >= 0")
        else:
            raw = t.get("sql") or "CANNOT_ANSWER: out of scope"
        return {"raw": raw, "sql": nl2sql.clean_sql(raw), "input_tokens": 1000, "output_tokens": 50}

    monkeypatch.setattr(nl2sql, "complete", fake_complete)
    ids = ["svi_hf_correlation", "top5_ami_tx_200", "count_hospitals_ma", "refuse_mortality"]
    assert run_evals.main(["--provider", "anthropic", "--model", "fake", "--trials", "4", "--ids", *ids,
                           "--price-in", "3", "--price-out", "15", "--out", str(tmp_path), "--concurrency", "1"]) == 0
    run_dir = next(tmp_path.iterdir())
    s = json.loads((run_dir / "summary.json").read_text())
    assert s["never_pass_tasks"] == ["svi_hf_correlation"]
    assert s["flaky_tasks"] == ["top5_ami_tx_200"]
    assert s["over_refusal_rate"] == pytest.approx(4 / 12)
    assert s["under_refusal_rate"] == 0
    assert s["overall"]["pass@4"] > s["overall"]["pass^4"]
    assert s["cost_usd"] == pytest.approx((16 * 1000 * 3 + 16 * 50 * 15) / 1e6)
    assert "Never passed" in (run_dir / "report.md").read_text()
    assert len((run_dir / "transcripts.jsonl").read_text().splitlines()) == 16

    # replay regrades saved transcripts with no model calls
    monkeypatch.setattr(nl2sql, "complete", lambda *a, **k: pytest.fail("replay must not call the model"))
    assert run_evals.main(["--provider", "replay", "--replay", str(run_dir / "transcripts.jsonl"),
                           "--out", str(tmp_path / "replay")]) == 0
    s2 = json.loads(next((tmp_path / "replay").iterdir()).joinpath("summary.json").read_text())
    assert s2["overall"]["trial_pass_rate"] == s["overall"]["trial_pass_rate"]

    # CI gate
    assert run_evals.main(["--provider", "replay", "--replay", str(run_dir / "transcripts.jsonl"),
                           "--out", str(tmp_path / "gate"), "--min-pass", "0.99"]) == 1


def test_row_order_does_not_matter_for_near_equal_values():
    """Regression: rows came back from DuckDB in varying order, and sorting on values rounded to 2 dp made
    0.6939 and 0.6863 tie, so they were paired with each other and a correct answer failed ~10% of runs."""
    ref = pd.DataFrame({"c": ["COPD", "HF", "AMI"], "share": [0.6939, 0.6863, 0.6970]})
    shuffled = ref.iloc[[1, 2, 0]].reset_index(drop=True)
    rounded = shuffled.assign(share=shuffled["share"].round(2))
    assert compare_results(ref, shuffled)["passed"]
    assert compare_results(ref, rounded)["passed"]


def test_relabelled_boolean_key_in_any_row_order():
    """Regression: the label map was read off row by row, so shuffled rows mapped 'High' to FALSE."""
    ref = pd.DataFrame({"high_svi": [False, True], "mean_err": [0.98, 1.02]})
    pred = pd.DataFrame({"grp": ["High SVI", "Low SVI"], "avg": [1.02, 0.98]})
    assert compare_results(ref, pred)["passed"]
    # Known limit: code cannot tell that 'High SVI' means TRUE, so swapped labels also pass.
    # That error is left to transcript review (see evals/README.md, Grading).
