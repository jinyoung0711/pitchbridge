"""API 테스트. 테스트 DB에 투구를 적재하고 실제 요청과 같은 경로로 호출한다."""

import psycopg
import pytest
from fastapi.testclient import TestClient
from test_load_core import run, statcast_pitch
from test_quality import DAY, good_pitch, load_file

from pitchbridge.api.main import app, get_conn
from pitchbridge.quality import QualityError


@pytest.fixture
def client(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def player_id(conn, source_player_id="7"):
    query = "SELECT player_id FROM core.dim_player WHERE source_player_id = %s"
    return conn.execute(query, (source_player_id,)).fetchone()[0]


def game_id(conn):
    return conn.execute("SELECT game_id FROM core.dim_game").fetchone()[0]


def test_health(client):
    response = client.get("/health")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})


def test_database_failure_is_503_without_details(client):
    def broken():
        raise psycopg.OperationalError("password authentication failed for user secret_user")

    app.dependency_overrides[get_conn] = broken
    response = client.get("/health")
    assert response.status_code == 503
    assert "secret_user" not in response.text


def test_summary_groups_by_pitch_type(conn, client):
    rows = [
        good_pitch(1, release_speed="90", release_spin_rate="2400"),
        good_pitch(2, release_speed="100", release_spin_rate=""),
        good_pitch(3, pitch_type="SL", release_speed="80"),
        statcast_pitch(None, str(DAY), pitch_number="4", pitch_type="", description="automatic_ball"),
    ]
    run(conn, "statcast", rows)
    body = client.get(f"/pitchers/{player_id(conn)}/summary").json()
    assert (body["n"], body["throws"]) == (3, "R")  # 던지지 않은 automatic_ball은 세지 않는다
    fastball, slider = body["pitch_types"]
    assert (fastball["pitch_type"], fastball["n"], slider["pitch_type"], slider["n"]) == ("FF", 2, "SL", 1)
    assert fastball["avg_speed_kmh"] == pytest.approx(95 * 1.609344, abs=0.01)
    assert fastball["avg_spin_rpm"] == 2400  # 회전수가 없는 투구는 평균에서 빠진다


def test_batter_has_empty_summary(conn, client):
    run(conn, "statcast", [good_pitch()])
    body = client.get(f"/pitchers/{player_id(conn, '8')}/summary").json()
    assert (body["n"], body["pitch_types"]) == (0, [])


def test_game_pitches_are_paged_in_thrown_order(conn, client):
    # Savant처럼 최근 투구부터 들어와도 던진 순서로 나와야 한다. 문자열로 정렬하면 10이 2보다 앞선다.
    rows = [good_pitch(1, at_bat_number=str(at_bat), inning=str(at_bat)) for at_bat in (10, 9, 2, 1)]
    run(conn, "statcast", rows)
    url = f"/games/{game_id(conn)}/pitches"

    innings, cursor, pages = [], 0, 0
    while cursor is not None:
        body = client.get(url, params={"limit": 2, "cursor": cursor}).json()
        innings += [pitch["inning"] for pitch in body["pitches"]]
        cursor, pages = body["next_cursor"], pages + 1
    assert (innings, pages) == ([1, 2, 9, 10], 2)


def test_abs_compares_rules_and_counts_excluded(conn, client):
    no_height = good_pitch(2, sz_top="3.21", sz_bot="1.0")
    run(conn, "statcast", [good_pitch(1), no_height, good_pitch(3, description="foul")])
    # 좌우로 26cm 벗어나 MLB 존은 벗어나고 KBO 존에는 걸치는 공으로 만든다.
    conn.execute(
        "UPDATE core.fact_pitch SET plate_x_mid_cm = 26, plate_z_mid_cm = 75, plate_z_back_cm = 72"
        " WHERE source_pitch_key = '1-1-1'"
    )
    pitcher = player_id(conn)
    assert client.get(f"/pitchers/{pitcher}/abs").json() == {
        "player_id": pitcher,
        "full_name": None,
        "n": 1,
        "excluded": 1,
        "base": {"rule_id": "mlb_2026", "strikes": 0},
        "target": {"rule_id": "kbo_2026", "strikes": 1},
        "ball_to_strike": 1,
        "strike_to_ball": 0,
    }


def test_unknown_rule_is_422_and_lists_rules(conn, client):
    run(conn, "statcast", [good_pitch()])
    response = client.get(f"/pitchers/{player_id(conn)}/abs", params={"target": "kbo_1999"})
    assert response.status_code == 422
    assert "kbo_1999" in response.json()["detail"] and "kbo_2026" in response.json()["detail"]


@pytest.mark.parametrize(
    "path,status",
    [
        ("/pitchers/999/summary", 404),
        ("/pitchers/999/abs", 404),
        ("/games/999/pitches", 404),
        ("/pitchers/abc/summary", 422),
        ("/games/1/pitches?limit=0", 422),
        ("/games/1/pitches?limit=501", 422),
        ("/quality/results?status=BAD", 422),
    ],
)
def test_bad_requests(client, path, status):
    assert client.get(path).status_code == status


def test_quality_results_filter_by_status(conn, client, tmp_path):
    load_file(conn, tmp_path, [good_pitch()])
    with pytest.raises(QualityError):
        load_file(conn, tmp_path, [good_pitch(), good_pitch()])  # 중복 키

    assert len(client.get("/quality/results").json()) == 11
    (failure,) = client.get("/quality/results", params={"status": "FAIL"}).json()
    assert (failure["check_name"], failure["partition_key"]) == ("duplicate_key", f"mlb/{DAY}")
    assert failure["details"]["examples"] == ["1-1-1"]
    latest = client.get("/quality/results", params={"limit": 1}).json()
    assert latest[0]["result_id"] == 11
