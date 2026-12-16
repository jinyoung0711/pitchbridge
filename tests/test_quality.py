"""품질 검사 테스트. 검사마다 정상일 때와 문제가 있을 때를 확인한다."""

import csv
import gzip
import io
from datetime import date

import pytest
from test_load_core import facts, run, statcast_pitch, trackman_pitch

from pitchbridge.cli import run_steps, statcast_file
from pitchbridge.load import STATCAST_COLUMNS, STATCAST_KEY
from pitchbridge.quality import QualityError, check_batch, check_raw

DAY = date(2026, 9, 2)


def good_pitch(number=1, **values):
    row = statcast_pitch("statcast 2026 FF", str(DAY), pitch_number=str(number), release_speed="97.0")
    return row | values


def check(conn, rows, source="statcast", raw_row_count=None):
    """적재한 뒤 {검사 이름: 결과}를 돌려준다."""
    run(conn, source, rows)
    (batch_id,) = conn.execute("SELECT max(batch_id) FROM ops.ingest_batch").fetchone()
    results = check_batch(conn, source, batch_id, len(rows) if raw_row_count is None else raw_row_count)
    return {result.check_name: result for result in results}


def load_file(conn, tmp_path, rows, steps=("stage", "core")):
    text = io.StringIO()
    writer = csv.DictWriter(text, STATCAST_COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    path = tmp_path / "day.csv.gz"
    path.write_bytes(gzip.compress(text.getvalue().encode()))
    return run_steps(conn, statcast_file(path, f"mlb/{DAY}", "MLB", (DAY, DAY)), steps)


def recorded(conn):
    return dict(conn.execute("SELECT check_name, status FROM ops.dq_result ORDER BY result_id").fetchall())


def test_good_batch_passes_every_check(conn):
    raw = check_raw([good_pitch(1), good_pitch(2)], STATCAST_KEY, (DAY, DAY))
    batch = check(conn, [good_pitch(1), good_pitch(2)])
    assert {result.status for result in [*raw, *batch.values()]} == {"PASS"}
    assert len(raw) + len(batch) == 9


def test_good_trackman_batch_passes(conn):
    results = check(conn, [trackman_pitch("trackman SL")], "trackman")
    assert {result.status for result in results.values()} == {"PASS"}


def test_duplicate_key_fails():
    result, _ = check_raw([good_pitch(1), good_pitch(1), good_pitch(2)], STATCAST_KEY, (DAY, DAY))
    assert (result.check_name, result.status, result.metric_value) == ("duplicate_key", "FAIL", 1)
    assert result.details["examples"] == ["1-1-1"]


def test_wrong_date_fails():
    _, result = check_raw([good_pitch(1), good_pitch(2, game_date="2026-09-03")], STATCAST_KEY, (DAY, DAY))
    assert (result.check_name, result.status, result.metric_value) == ("game_date", "FAIL", 1)


def test_row_count_difference_fails(conn):
    result = check(conn, [good_pitch()], raw_row_count=2)["row_count"]
    assert (result.status, result.metric_value) == ("FAIL", 1)


def test_wrong_plane_fails(conn):
    """중간면으로 잰 투구에 2025년 날짜를 붙이면 앞면 기준으로 비교해 오차가 커진다."""
    result = check(conn, [good_pitch(game_date="2025-09-02")])["trajectory_median"]
    assert result.status == "FAIL"
    assert result.details["median_ft"] > 0.04


def test_batch_without_any_trajectory_fails(conn):
    """궤적을 하나도 못 구했다면 측정면이 맞는지 알 수 없으므로 통과시키지 않는다."""
    results = check(conn, [statcast_pitch(None, str(DAY))])
    assert results["trajectory_median"].status == "FAIL"
    assert (results["missing_tracking"].status, results["missing_tracking"].metric_value) == ("WARN", 1)


def test_automatic_ball_is_not_missing_tracking(conn):
    results = check(conn, [statcast_pitch(None, str(DAY), description="automatic_ball")])
    assert results["trajectory_median"].status == "PASS"
    assert results["missing_tracking"].status == "PASS"


def test_empty_day_passes(conn):
    assert {result.status for result in check(conn, []).values()} == {"PASS"}


@pytest.mark.parametrize(
    "check_name,values",
    [
        ("pitch_residual", {"plate_z": "3.0"}),
        ("unmapped_pitch_type", {"pitch_type": "UN"}),
        ("batter_height", {"sz_bot": "1.70"}),
        ("speed_range", {"release_speed": "111"}),
        ("speed_range", {"release_speed": "39"}),
    ],
)
def test_single_odd_pitch_is_a_warning(conn, check_name, values):
    """세 개 중 하나만 이상하면 배치는 살리고 해당 검사만 경고한다."""
    results = check(conn, [good_pitch(1), good_pitch(2), good_pitch(3, **values)])
    assert {name for name, result in results.items() if result.status != "PASS"} == {check_name}
    assert (results[check_name].status, results[check_name].metric_value) == ("WARN", 1)


def test_fail_keeps_old_core_rows_and_records_result(conn, tmp_path):
    load_file(conn, tmp_path, [good_pitch(1)])
    before = facts(conn)
    assert set(recorded(conn).values()) == {"PASS"}

    shifted = [good_pitch(1, plate_z="2.70"), good_pitch(2, plate_z="2.70")]  # 벤더 값이 약 2.5cm 어긋남
    with pytest.raises(QualityError, match="trajectory_median"):
        load_file(conn, tmp_path, shifted)

    assert facts(conn) == before
    assert recorded(conn)["trajectory_median"] == "FAIL"
    statuses = conn.execute("SELECT status FROM ops.ingest_batch ORDER BY batch_id").fetchall()
    assert statuses == [("LOADED",), ("FAILED",)]


def test_raw_fail_stops_before_staging(conn, tmp_path):
    with pytest.raises(QualityError, match="duplicate_key"):
        load_file(conn, tmp_path, [good_pitch(1), good_pitch(1)])
    assert conn.execute("SELECT count(*) FROM stg.statcast_pitch").fetchone() == (0,)
    assert recorded(conn) == {"duplicate_key": "FAIL", "game_date": "PASS"}


def test_warning_does_not_stop_loading(conn, tmp_path):
    assert load_file(conn, tmp_path, [good_pitch(1, pitch_type="UN")]) == 1
    assert recorded(conn)["unmapped_pitch_type"] == "WARN"
    assert len(facts(conn)) == 1


def test_steps_run_separately(conn, tmp_path):
    """Airflow처럼 단계를 나눠 실행해도 한 번에 실행한 것과 같은 배치를 이어서 쓴다."""
    load_file(conn, tmp_path, [good_pitch(1)], steps=("stage",))
    assert facts(conn) == []
    assert conn.execute("SELECT batch_id, status FROM ops.ingest_batch").fetchall() == [(1, "STAGED")]

    load_file(conn, tmp_path, [good_pitch(1)], steps=("core",))
    assert len(facts(conn)) == 1
    assert conn.execute("SELECT batch_id, status FROM ops.ingest_batch").fetchall() == [(1, "LOADED")]
    assert len(recorded(conn)) == 9


def test_core_without_stage_fails(conn, tmp_path):
    with pytest.raises(QualityError, match="row_count"):
        load_file(conn, tmp_path, [good_pitch(1)], steps=("core",))
