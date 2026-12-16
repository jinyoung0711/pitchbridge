"""수집 이력을 기록하고 벤더별 테이블(stg)에 적재한다."""

from collections.abc import Iterable, Sequence
from datetime import datetime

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

TRACKMAN_KEY = ("game_seq", "pitch_no")
# stg.trackman_pitch 컬럼 → CSV 컬럼
TRACKMAN_COLUMNS = {
    "game_seq": "game_seq",
    "pitch_no": "PitchNo",
    "anonymized_date": "Date",
    "pitcher_id": "PitcherId",
    "batter_id": "BatterId",
    "pitcher_team": "PitcherTeam",
    "batter_team": "BatterTeam",
    "pitcher_throws": "PitcherThrows",
    "batter_side": "BatterSide",
    "inning": "Inning",
    "top_bottom": "Top/Bottom",
    "balls": "Balls",
    "strikes": "Strikes",
    "outs": "Outs",
    "tagged_pitch_type": "TaggedPitchType",
    "auto_pitch_type": "AutoPitchType",
    "pitch_call": "PitchCall",
    "rel_speed": "RelSpeed",
    "spin_rate": "SpinRate",
    "spin_axis": "SpinAxis",
    "rel_height": "RelHeight",
    "rel_side": "RelSide",
    "extension": "Extension",
    "induced_vert_break": "InducedVertBreak",
    "horz_break": "HorzBreak",
    "x0": "x0",
    "y0": "y0",
    "z0": "z0",
    "vx0": "vx0",
    "vy0": "vy0",
    "vz0": "vz0",
    "ax0": "ax0",
    "ay0": "ay0",
    "az0": "az0",
    "plate_loc_height": "PlateLocHeight",
    "plate_loc_side": "PlateLocSide",
    "pitch_location_confidence": "PitchLocationConfidence",
}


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


def merge_rows(
    conn: psycopg.Connection, table: str, key: Sequence[str], columns: Sequence[str], rows: Iterable[Sequence]
) -> int:
    """stg 테이블에 적재한 행 수를 돌려준다. 키가 같은 행은 새 값으로 바꾼다.

    COPY는 빠르지만 ON CONFLICT를 쓸 수 없어, 임시 테이블을 거쳐 합친다.
    """
    target = sql.Identifier("stg", table)
    names = sql.SQL(", ").join(map(sql.Identifier, columns))
    updates = sql.SQL(", ").join(
        sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(c)) for c in columns if c not in key
    )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE TEMP TABLE incoming (LIKE {}) ON COMMIT DROP").format(target))
        with cur.copy(sql.SQL("COPY incoming ({}) FROM STDIN").format(names)) as copy:
            for row in rows:
                copy.write_row(row)
        cur.execute(
            sql.SQL(
                "INSERT INTO {target} ({names}) SELECT {names} FROM incoming ON CONFLICT ({key}) DO UPDATE SET {updates}"
            ).format(target=target, names=names, key=sql.SQL(", ").join(map(sql.Identifier, key)), updates=updates)
        )
        return cur.rowcount


def stage_statcast(conn: psycopg.Connection, batch_id: int, competition: str, rows: Sequence[dict[str, str]]) -> int:
    """빈 문자열은 NULL로 바꿔 stg.statcast_pitch에 적재한다."""
    return merge_rows(
        conn,
        "statcast_pitch",
        STATCAST_KEY,
        ("batch_id", "competition", *STATCAST_COLUMNS),
        ((batch_id, competition, *(row[c] or None for c in STATCAST_COLUMNS)) for row in rows),
    )


def stage_trackman(conn: psycopg.Connection, batch_id: int, rows: Sequence[dict[str, str]]) -> int:
    """빈 문자열은 NULL로 바꿔 stg.trackman_pitch에 적재한다."""

    def values(row: dict[str, str]):
        # 원본 날짜는 월/일/연 순서다. DB 설정에 기대지 않고 직접 바꾼다.
        row = row | {"Date": datetime.strptime(row["Date"], "%m/%d/%Y").date()}
        return (batch_id, *(row[c] or None for c in TRACKMAN_COLUMNS.values()))

    return merge_rows(conn, "trackman_pitch", TRACKMAN_KEY, ("batch_id", *TRACKMAN_COLUMNS), map(values, rows))
