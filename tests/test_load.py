"""stg와 실행 명령 테스트. 실제 파일 대신 필요한 값만 넣은 투구를 쓴다."""

import csv
import gzip
import io
from datetime import date

import psycopg
import pytest
from test_trajectory import CASES

from pitchbridge.cli import parse_args, run_days, run_steps, statcast_file, trackman_file
from pitchbridge.load import STATCAST_COLUMNS, TRACKMAN_COLUMNS, TRACKMAN_TRAJECTORY
from pitchbridge.quality import QualityError

KEY = "mlb/2026-09-02"
DAY = date(2026, 9, 2)


def pitch(number, **values):
    row = dict.fromkeys(STATCAST_COLUMNS, "")
    row |= {"game_pk": "1", "at_bat_number": "1", "pitch_number": str(number)}
    row |= {"game_date": "2026-09-02", "pitcher": "7", "batter": "8", "release_speed": "95.5"}
    row |= {"description": "automatic_ball"}  # 궤적이 없어도 정상인 투구
    return row | values


@pytest.fixture
def load(conn, tmp_path):
    """투구 목록을 원본 파일로 만들어 적재한다."""

    def _load(rows, competition="MLB"):
        text = io.StringIO()
        writer = csv.DictWriter(text, STATCAST_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
        path = tmp_path / "day.csv.gz"
        path.write_bytes(gzip.compress(text.getvalue().encode("utf-8-sig")))
        return run_steps(conn, statcast_file(path, KEY, competition, (DAY, DAY)))

    return _load


def pitches(conn):
    return conn.execute("SELECT * FROM stg.statcast_pitch ORDER BY pitch_number").fetchall()


def batches(conn):
    return conn.execute("SELECT batch_id, row_count, status FROM ops.ingest_batch ORDER BY batch_id").fetchall()


def test_loads_values_and_empty_string_becomes_null(conn, load):
    assert load([pitch(1, pitch_type=""), pitch(2, pitch_type="FF")], "WBC") == 2
    rows = conn.execute(
        "SELECT game_date, competition, pitch_type, release_speed FROM stg.statcast_pitch ORDER BY pitch_number"
    ).fetchall()
    assert rows == [(date(2026, 9, 2), "WBC", None, 95.5), (date(2026, 9, 2), "WBC", "FF", 95.5)]
    assert batches(conn) == [(1, 2, "LOADED")]


def test_loading_twice_changes_nothing(conn, load):
    load([pitch(1), pitch(2)])
    before = pitches(conn), batches(conn)
    load([pitch(1), pitch(2)])
    assert (pitches(conn), batches(conn)) == before


def test_corrected_value_replaces_old_value(conn, load):
    load([pitch(1), pitch(2)])
    load([pitch(1, release_speed="90.5"), pitch(2)])
    speeds = conn.execute("SELECT release_speed, batch_id FROM stg.statcast_pitch ORDER BY pitch_number").fetchall()
    assert speeds == [(90.5, 2), (95.5, 2)]
    assert len(batches(conn)) == 2  # 내용이 달라졌으므로 수집 이력은 새로 남는다


@pytest.mark.parametrize(
    "bad_rows",
    [[pitch(1), pitch(2, release_speed="fast")], [pitch(1), pitch(1)]],
    ids=["wrong_type", "duplicate_key"],
)
def test_failure_keeps_old_rows_and_records_failed(conn, load, bad_rows):
    load([pitch(1)])
    before = pitches(conn)
    with pytest.raises((psycopg.Error, QualityError)):
        load(bad_rows)
    assert pitches(conn) == before
    assert batches(conn) == [(1, 1, "LOADED"), (2, 2, "FAILED")]


def test_run_days_continues_after_failure(conn, tmp_path):
    """둘째 날만 실패하는 수집기로 첫날과 셋째 날이 적재되는지 본다."""

    class FakeClient:
        def download_day(self, day):
            if day == date(2026, 9, 2):
                raise TimeoutError
            path = tmp_path / f"{day}.csv.gz"
            row = pitch(1, game_pk=str(day.day), game_date=str(day))
            path.write_bytes(gzip.compress(",".join(row).encode() + b"\n" + ",".join(row.values()).encode()))
            return path

    assert run_days(conn, FakeClient(), date(2026, 9, 1), date(2026, 9, 3)) == [date(2026, 9, 2)]
    days = conn.execute("SELECT game_date FROM stg.statcast_pitch ORDER BY 1").fetchall()
    assert days == [(date(2026, 9, 1),), (date(2026, 9, 3),)]


def test_day_without_games_is_loaded_as_zero_rows(conn, load):
    assert load([]) == 0
    assert batches(conn) == [(1, 0, "LOADED")]


def test_trackman_games_are_split_and_reload_changes_nothing(conn, tmp_path):
    """같은 날 두 경기라 날짜와 투구 번호가 겹치는 파일."""
    _, _, p, v, a, (_, vendor_z) = next(case for case in CASES if case[0] == "trackman SL")
    trajectory = (*p, *v, *a)
    columns = [name for name in TRACKMAN_COLUMNS.values() if name != "game_seq"]
    text = io.StringIO()
    writer = csv.DictWriter(text, columns, restval="")
    writer.writeheader()
    for number in (1, 2, 1, 2):
        writer.writerow(
            {"PitchNo": number, "Date": "11/9/2022", "PitcherId": "10", "BatterId": "20"}
            | {"PitcherThrows": "Undefined", "RelSpeed": "80.5", "PlateLocHeight": vendor_z}
            | dict(zip(TRACKMAN_TRAJECTORY, trajectory, strict=True))
        )
    path = tmp_path / "track_combo_v3.csv.gz"
    path.write_bytes(gzip.compress(text.getvalue().encode()))

    expected = [(game, no, date(2022, 11, 9), "Undefined", 80.5, None) for game in (1, 2) for no in (1, 2)]
    for _ in range(2):
        assert run_steps(conn, trackman_file(path)) == 4
        rows = conn.execute(
            "SELECT game_seq, pitch_no, anonymized_date, pitcher_throws, rel_speed, spin_rate "
            "FROM stg.trackman_pitch ORDER BY 1, 2"
        ).fetchall()
        assert rows == expected
    assert conn.execute("SELECT source, row_count, status FROM ops.ingest_batch").fetchall() == [
        ("trackman", 4, "LOADED")
    ]


def test_end_date_defaults_to_one_day():
    args = parse_args(["run", "--source", "statcast", "--date", "2026-09-02"])
    assert args.end_date == args.date == date(2026, 9, 2)


@pytest.mark.parametrize(
    "argv",
    [
        ["run", "--source", "statcast"],
        ["run", "--source", "wbc"],
        ["run", "--source", "wbc", "--pitcher", "1", "--date", "2026-09-02"],
        ["run", "--source", "statcast", "--date", "2026-13-01"],
        ["run", "--source", "statcast", "--date", "2026-09-02", "--end-date", "2026-09-01"],
        ["run", "--source", "wbc", "--pitcher", "1", "--end-date", "2026-09-02"],
        ["run", "--source", "trackman"],
        ["run", "--source", "wbc", "--pitcher", "1", "--step", "stage"],
        ["run", "--source", "trackman", "--file", "a.csv", "--date", "2026-09-02"],
    ],
)
def test_wrong_arguments_are_rejected(argv):
    with pytest.raises(SystemExit):
        parse_args(argv)
