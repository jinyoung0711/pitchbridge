"""API가 쓰는 조회. 값은 모두 파라미터로 넘긴다."""

from typing import Any

import psycopg
from psycopg.rows import dict_row

Row = dict[str, Any]


def _all(conn: psycopg.Connection, query: str, params: Row) -> list[Row]:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, params).fetchall()


def _one(conn: psycopg.Connection, query: str, params: Row) -> Row | None:
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(query, params).fetchone()


def player(conn: psycopg.Connection, player_id: int) -> Row | None:
    return _one(
        conn, "SELECT player_id, full_name, throws FROM core.dim_player WHERE player_id = %(id)s", {"id": player_id}
    )


def game(conn: psycopg.Connection, game_id: int) -> Row | None:
    return _one(
        conn,
        """
        SELECT game_id, competition, game_date, home_team, away_team, venue_name
        FROM core.dim_game WHERE game_id = %(id)s
        """,
        {"id": game_id},
    )


def rule_ids(conn: psycopg.Connection) -> list[str]:
    return [row["rule_id"] for row in _all(conn, "SELECT rule_id FROM core.abs_rule ORDER BY rule_id", {})]


def pitch_type_summary(conn: psycopg.Connection, player_id: int) -> list[Row]:
    """구종별 평균. avg는 NULL을 빼고 계산하므로 일부 값이 없는 투구가 있어도 된다."""
    return _all(
        conn,
        """
        SELECT pitch_type, count(*) AS n,
               avg(release_speed_kmh) AS avg_speed_kmh, avg(spin_rate_rpm) AS avg_spin_rpm,
               avg(move_side_cm) AS avg_move_side_cm, avg(move_vert_cm) AS avg_move_vert_cm
        FROM core.fact_pitch
        WHERE pitcher_id = %(id)s AND pitch_call <> 'NO_PITCH'
        GROUP BY pitch_type
        ORDER BY n DESC, pitch_type
        """,
        {"id": player_id},
    )


def game_pitches(conn: psycopg.Connection, game_id: int, cursor: int, limit: int) -> list[Row]:
    """pitch_id가 cursor보다 큰 투구부터 돌려준다. OFFSET과 달리 뒤쪽을 조회해도 앞을 다시 읽지 않는다."""
    return _all(
        conn,
        """
        SELECT pitch_id, pitcher_id, batter_id, inning, balls, strikes, outs, pitch_type, pitch_call,
               release_speed_kmh, spin_rate_rpm, move_side_cm, move_vert_cm,
               plate_x_front_cm, plate_z_front_cm, plate_x_mid_cm, plate_z_mid_cm, plate_z_back_cm
        FROM core.fact_pitch
        WHERE game_id = %(id)s AND pitch_id > %(cursor)s
        ORDER BY pitch_id
        LIMIT %(limit)s
        """,
        {"id": game_id, "cursor": cursor, "limit": limit},
    )


def abs_comparison(conn: psycopg.Connection, player_id: int, base: str, target: str) -> Row:
    """치지 않은 공(taken) 중 판정할 수 있는 공(n)을 두 규정으로 판정해 비교한다."""
    return _one(
        conn,
        """
        SELECT count(*) AS n,
               (SELECT count(*) FROM core.fact_pitch
                WHERE pitcher_id = %(id)s AND pitch_call IN ('BALL', 'CALLED_STRIKE')) AS taken,
               count(*) FILTER (WHERE b.is_strike) AS base_strikes,
               count(*) FILTER (WHERE t.is_strike) AS target_strikes,
               count(*) FILTER (WHERE NOT b.is_strike AND t.is_strike) AS ball_to_strike,
               count(*) FILTER (WHERE b.is_strike AND NOT t.is_strike) AS strike_to_ball
        FROM mart.v_abs_judgement b
        JOIN mart.v_abs_judgement t USING (pitch_id)
        WHERE b.pitcher_id = %(id)s AND b.rule_id = %(base)s AND t.rule_id = %(target)s
        """,
        {"id": player_id, "base": base, "target": target},
    )


def quality_results(conn: psycopg.Connection, status: str | None, limit: int) -> list[Row]:
    return _all(
        conn,
        """
        SELECT r.result_id, r.batch_id, b.source, b.partition_key, r.check_name, r.status,
               r.metric_value, r.threshold, r.details, r.checked_at
        FROM ops.dq_result r
        JOIN ops.ingest_batch b USING (batch_id)
        WHERE %(status)s::text IS NULL OR r.status = %(status)s
        ORDER BY r.result_id DESC
        LIMIT %(limit)s
        """,
        {"status": status, "limit": limit},
    )
