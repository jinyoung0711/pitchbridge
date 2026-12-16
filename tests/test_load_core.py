"""core.fact_pitch 적재 테스트. 궤적은 test_trajectory.py의 실제 투구를 쓴다."""

import pytest
from psycopg.rows import dict_row
from test_trajectory import CASES

from pitchbridge.load import (
    STATCAST_COLUMNS,
    STATCAST_TRAJECTORY,
    TRACKMAN_COLUMNS,
    TRACKMAN_TRAJECTORY,
    load_core,
    register_batch,
    stage_statcast,
    stage_trackman,
)

TRACKS = {name: (*p, *v, *a, *expected) for name, _, p, v, a, expected in CASES}


def statcast_pitch(track, day, **values):
    row = dict.fromkeys(STATCAST_COLUMNS, "")
    row |= {"game_pk": "1", "at_bat_number": "1", "pitch_number": "1", "game_date": day}
    row |= {"pitcher": "7", "batter": "8", "p_throws": "R", "pitch_type": "FF", "description": "ball"}
    row |= {"home_team": "SEA", "away_team": "NYY", "sz_top": "3.21", "sz_bot": "1.62"}
    if track:
        row |= dict(zip((*STATCAST_TRAJECTORY, "plate_x", "plate_z"), map(str, TRACKS[track]), strict=True))
    return row | values


def trackman_pitch(track, **values):
    row = dict.fromkeys(TRACKMAN_COLUMNS.values(), "")
    row |= {"game_seq": "1", "PitchNo": "1", "Date": "1/4/1900", "PitcherId": "7", "BatterId": "8"}
    row |= {"PitcherThrows": "Right", "AutoPitchType": "Slider", "PitchCall": "StrikeCalled"}
    *trajectory, _, vendor_z = TRACKS[track]
    row |= dict(zip(TRACKMAN_TRAJECTORY, map(str, trajectory), strict=True)) | {"PlateLocHeight": str(vendor_z)}
    return row | values


def run(conn, source, rows, sha="a"):
    batch_id = register_batch(conn, source, "test", "test.csv.gz", sha * 64, len(rows))
    if source == "statcast":
        stage_statcast(conn, batch_id, "MLB", rows)
    else:
        stage_trackman(conn, batch_id, rows)
    return load_core(conn, source, batch_id)


def facts(conn):
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute("SELECT * FROM core.fact_pitch ORDER BY pitch_id").fetchall()


@pytest.mark.parametrize(
    "track,day,height",
    [("statcast 2025 FF", "2025-09-03", None), ("statcast 2026 FF", "2026-09-02", pytest.approx(182.88))],
)
def test_statcast_uses_plane_of_the_game_date(conn, track, day, height):
    assert run(conn, "statcast", [statcast_pitch(track, day)]) == 1
    (fact,) = facts(conn)
    assert fact["plate_residual_cm"] < 0.1  # 다른 면으로 계산하면 1cm를 넘는다
    assert fact["batter_height_cm"] == height
    assert (fact["source_pitch_key"], fact["pitch_type"], fact["pitch_call"]) == ("1-1-1", "FF", "BALL")


def test_trackman_ignores_anonymized_date(conn):
    run(conn, "trackman", [trackman_pitch("trackman SI")])
    (fact,) = facts(conn)
    assert fact["plate_residual_cm"] < 0.1
    assert fact["plate_x_front_cm"] == pytest.approx(-0.95868 * 30.48, abs=0.6)
    assert conn.execute("SELECT competition, game_date FROM core.dim_game").fetchall() == [("COLLEGE", None)]


def test_pitch_without_tracking_is_kept_with_nulls(conn):
    run(conn, "statcast", [statcast_pitch(None, "2026-09-02", description="automatic_ball")])
    (fact,) = facts(conn)
    assert fact["pitch_call"] == "NO_PITCH"
    assert fact["plate_z_mid_cm"] is None and fact["plate_residual_cm"] is None


def test_loading_twice_changes_nothing(conn):
    rows = [statcast_pitch("statcast 2026 FF", "2026-09-02")]
    run(conn, "statcast", rows)
    before = facts(conn)
    run(conn, "statcast", rows)
    assert facts(conn) == before


def test_corrected_value_replaces_old_value(conn):
    run(conn, "statcast", [statcast_pitch("statcast 2026 FF", "2026-09-02")])
    (before,) = facts(conn)
    run(conn, "statcast", [statcast_pitch("statcast 2026 FF", "2026-09-02", pitch_type="SI")], sha="b")
    (after,) = facts(conn)
    assert (before["pitch_type"], after["pitch_type"]) == ("FF", "SI")
    assert after["pitch_id"] == before["pitch_id"]


def test_unknown_hand_does_not_erase_known_hand(conn):
    run(conn, "trackman", [trackman_pitch("trackman SL"), trackman_pitch("trackman SL", PitchNo="2")])
    run(conn, "trackman", [trackman_pitch("trackman SL", PitchNo="3", PitcherThrows="Undefined")], sha="b")
    players = conn.execute("SELECT source_player_id, throws FROM core.dim_player ORDER BY 1").fetchall()
    assert players == [("7", "R"), ("8", None)]


def test_missing_source_spec_is_an_error(conn):
    with pytest.raises(ValueError, match="측정 기준이 없습니다"):
        run(conn, "statcast", [statcast_pitch("statcast 2025 FF", "2014-09-03")])
    assert facts(conn) == []
