"""ABS 재판정(mart.v_abs_judgement) 테스트."""

from datetime import date

import pytest

from pitchbridge.cli import run_steps, statcast_file
from pitchbridge.extract.savant import WBC_PERIOD, SavantClient

# 키 180cm인 타자의 존 (cm). 공 반지름 3.683cm만큼 넓혀서 판정한다.
#            좌우     위        아래     끝면 위    끝면 아래
# mlb_2026  25.273   99.983   44.917   (확인 안 함)
# kbo_2026  27.273  104.033   44.989   102.533   43.489
CENTER = {"x": 0.0, "z_mid": 75.0, "z_back": 72.0}


@pytest.fixture
def judge(conn):
    """투구 하나를 core에 직접 넣고 {규정: 스트라이크 여부}를 돌려준다."""
    conn.execute(
        """
        INSERT INTO ops.ingest_batch (source, partition_key, raw_path, sha256, row_count)
        VALUES ('statcast', 'test', 'test', repeat('a', 64), 1);
        INSERT INTO core.dim_game (source, source_game_id, competition) VALUES ('statcast', '1', 'MLB');
        INSERT INTO core.dim_player (source, source_player_id) VALUES ('statcast', '7');
        """
    )

    def _judge(x, z_mid, z_back, height=180.0, pitch_call="BALL"):
        conn.execute(
            """
            INSERT INTO core.fact_pitch (source, source_pitch_key, batch_id, game_id, pitcher_id, batter_id,
              pitch_call, plate_x_mid_cm, plate_z_mid_cm, plate_z_back_cm, batter_height_cm)
            VALUES ('statcast', '1-1-1', 1, 1, 1, 1, %s, %s, %s, %s, %s)
            """,
            (pitch_call, x, z_mid, z_back, height),
        )
        return dict(conn.execute("SELECT rule_id, is_strike FROM mart.v_abs_judgement").fetchall())

    return _judge


@pytest.mark.parametrize(
    "pitch,mlb,kbo",
    [
        ({}, True, True),
        ({"x": 25.2}, True, True),
        ({"x": -26.0}, False, True),  # KBO 존이 좌우로 2cm씩 넓다
        ({"x": 27.3}, False, False),
        ({"z_mid": 102.0, "z_back": 99.0}, False, True),  # KBO 존이 위로 더 높다
        ({"z_mid": 104.1, "z_back": 101.0}, False, False),
        ({"z_mid": 44.95, "z_back": 43.6}, True, False),  # 아래는 두 존이 거의 같다
        ({"z_mid": 46.0, "z_back": 43.5}, True, True),
        ({"z_mid": 46.0, "z_back": 43.4}, True, False),  # 중간면은 통과하고 끝면에서 존 아래로 떨어진다
    ],
)
def test_zone_edges(judge, pitch, mlb, kbo):
    result = judge(**(CENTER | pitch))
    assert (result["mlb_2026"], result["kbo_2026"]) == (mlb, kbo)


@pytest.mark.parametrize("values", [{"height": None}, {"x": None}, {"pitch_call": "FOUL"}, {"pitch_call": "NO_PITCH"}])
def test_pitch_that_cannot_be_judged_is_excluded(judge, values):
    assert judge(**(CENTER | values)) == {}


def test_new_rule_needs_only_a_row(conn, judge):
    """공 중심이 들어와야 하는 규정을 추가하면 코드나 투구 데이터를 바꾸지 않고 판정된다."""
    with conn.transaction(force_rollback=True):
        conn.execute("INSERT INTO core.abs_rule VALUES ('center', 0.5575, 0.2704, 47.18, true, 1.5, false, NULL)")
        result = judge(**(CENTER | {"x": 25.0}))
    assert (result["kbo_2026"], result["center"]) == (True, False)


@pytest.mark.network
@pytest.mark.parametrize(
    "day,expected",
    [
        (date(2026, 7, 8), (2289, 706, 786, 91, 11)),
        (date(2026, 9, 2), (2335, 716, 805, 101, 12)),
        (None, (40, 11, 13, 2, 0)),
    ],
    ids=["mlb_2026-07-08", "mlb_2026-09-02", "wbc_gwak"],
)
def test_matches_plan_baseline(conn, raw_dir, day, expected):
    """PROJECT_PLAN.md 8장의 기준값. 원본이 없으면 Savant에서 받는다."""
    client = SavantClient(raw_dir)
    if day:
        run_steps(conn, statcast_file(client.download_day(day), f"mlb/{day}", "MLB", (day, day)))
    else:
        run_steps(conn, statcast_file(client.download_wbc_pitcher(808971), "wbc/808971", "WBC", WBC_PERIOD))
    result = conn.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE mlb.is_strike), count(*) FILTER (WHERE kbo.is_strike),
               count(*) FILTER (WHERE NOT mlb.is_strike AND kbo.is_strike),
               count(*) FILTER (WHERE mlb.is_strike AND NOT kbo.is_strike)
        FROM mart.v_abs_judgement mlb JOIN mart.v_abs_judgement kbo USING (pitch_id)
        WHERE mlb.rule_id = 'mlb_2026' AND kbo.rule_id = 'kbo_2026'
        """
    ).fetchone()
    assert result == expected
