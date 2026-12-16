"""수집 이력을 기록하고 벤더별 테이블(stg)에 적재한다."""

from collections.abc import Sequence

import psycopg
from psycopg import sql

STATCAST_KEY = ("game_pk", "at_bat_number", "pitch_number")
# CSV와 stg.statcast_pitch에서 이름이 같은 컬럼
STATCAST_COLUMNS = (
    *STATCAST_KEY,
    *("game_date", "game_type", "home_team", "away_team"),
    *("pitcher", "batter", "player_name", "p_throws", "stand"),
    *("inning", "inning_topbot", "balls", "strikes", "outs_when_up"),
    *("pitch_type", "description", "events"),
    *("release_speed", "release_spin_rate", "spin_axis"),
    *("release_pos_x", "release_pos_y", "release_pos_z", "release_extension"),
    *("pfx_x", "pfx_z", "vx0", "vy0", "vz0", "ax", "ay", "az"),
    *("plate_x", "plate_z", "sz_top", "sz_bot"),
)


def register_batch(
    conn: psycopg.Connection, source: str, partition_key: str, raw_path: str, sha256: str, row_count: int
) -> int:
    """수집 이력을 남기고 batch_id를 돌려준다. 같은 내용이면 기존 배치를 다시 쓴다."""
    row = conn.execute(
        """
        INSERT INTO ops.ingest_batch (source, partition_key, raw_path, sha256, row_count)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (source, partition_key, sha256)
        DO UPDATE SET raw_path = EXCLUDED.raw_path, row_count = EXCLUDED.row_count, status = 'FETCHED'
        RETURNING batch_id
        """,
        (source, partition_key, raw_path, sha256, row_count),
    ).fetchone()
    return row[0]


def set_batch_status(conn: psycopg.Connection, batch_id: int, status: str) -> None:
    conn.execute("UPDATE ops.ingest_batch SET status = %s WHERE batch_id = %s", (status, batch_id))


def stage_statcast(conn: psycopg.Connection, batch_id: int, competition: str, rows: Sequence[dict[str, str]]) -> int:
    """stg.statcast_pitch에 적재한 행 수를 돌려준다. 이미 있는 투구는 새 값으로 바꾼다.

    COPY는 빠르지만 ON CONFLICT를 쓸 수 없어, 임시 테이블을 거쳐 합친다.
    """
    columns = ("batch_id", "competition", *STATCAST_COLUMNS)
    names = sql.SQL(", ").join(map(sql.Identifier, columns))
    updates = sql.SQL(", ").join(
        sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(c)) for c in columns if c not in STATCAST_KEY
    )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE incoming (LIKE stg.statcast_pitch) ON COMMIT DROP")
        with cur.copy(sql.SQL("COPY incoming ({}) FROM STDIN").format(names)) as copy:
            for row in rows:
                # 빈 문자열은 NULL로 바꾼다.
                copy.write_row((batch_id, competition, *(row[c] or None for c in STATCAST_COLUMNS)))
        cur.execute(
            sql.SQL(
                "INSERT INTO stg.statcast_pitch ({names}) SELECT {names} FROM incoming "
                "ON CONFLICT ({key}) DO UPDATE SET {updates}"
            ).format(names=names, key=sql.SQL(", ").join(map(sql.Identifier, STATCAST_KEY)), updates=updates)
        )
        return cur.rowcount
