"""수집 이력을 기록하고 벤더별 테이블(stg)과 표준 테이블(core)에 적재한다."""

import logging
from collections.abc import Iterable, Sequence
from datetime import datetime

import numpy as np
import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from pitchbridge.extract.statsapi import StatsApiClient
from pitchbridge.standardize import (
    batter_height_cm,
    plate_location,
    standardize_hand,
    standardize_statcast,
    standardize_trackman,
)

log = logging.getLogger(__name__)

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
    """테이블에 적재한 행 수를 돌려준다. 키가 같은 행은 새 값으로 바꾼다.

    COPY는 빠르지만 ON CONFLICT를 쓸 수 없어, 임시 테이블을 거쳐 합친다.
    """
    target = sql.Identifier(*table.split("."))
    names = sql.SQL(", ").join(map(sql.Identifier, columns))
    updates = sql.SQL(", ").join(
        sql.SQL("{0} = EXCLUDED.{0}").format(sql.Identifier(c)) for c in columns if c not in key
    )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            sql.SQL("CREATE TEMP TABLE incoming ON COMMIT DROP AS SELECT {} FROM {} WITH NO DATA").format(names, target)
        )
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
        "stg.statcast_pitch",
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

    return merge_rows(conn, "stg.trackman_pitch", TRACKMAN_KEY, ("batch_id", *TRACKMAN_COLUMNS), map(values, rows))


# 투구 날짜에 맞는 측정 기준을 함께 읽는다.
# 던진 순서대로 읽어 pitch_id도 그 순서로 매긴다. API가 pitch_id 순서로 투구를 돌려준다.
STATCAST_BATCH_QUERY = """
SELECT s.*, spec.plate_plane_y_ft, spec.side_sign
FROM stg.statcast_pitch s
LEFT JOIN core.source_spec spec
  ON spec.source = 'statcast' AND s.game_date >= spec.valid_from AND s.game_date < spec.valid_to
WHERE s.batch_id = %s
ORDER BY s.game_pk, s.at_bat_number, s.pitch_number
"""
# TrackMan 공개 파일의 날짜는 익명화되어 있어 쓸 수 없다. 현재 기준을 쓴다.
TRACKMAN_BATCH_QUERY = """
SELECT t.*, spec.plate_plane_y_ft, spec.side_sign
FROM stg.trackman_pitch t
LEFT JOIN core.source_spec spec ON spec.source = 'trackman' AND spec.valid_to = 'infinity'
WHERE t.batch_id = %s
ORDER BY t.game_seq, t.pitch_no
"""
STATCAST_TRAJECTORY = ("release_pos_x", "release_pos_y", "release_pos_z", "vx0", "vy0", "vz0", "ax", "ay", "az")
TRACKMAN_TRAJECTORY = ("x0", "y0", "z0", "vx0", "vy0", "vz0", "ax0", "ay0", "az0")


def load_core(conn: psycopg.Connection, source: str, batch_id: int) -> int:
    """stg의 한 배치를 표준화해 core.fact_pitch에 적재하고 행 수를 돌려준다."""
    statcast = source == "statcast"
    with conn.transaction():
        pitch_types = dict(
            conn.execute("SELECT raw_code, std_code FROM core.pitch_type_map WHERE source = %s", (source,)).fetchall()
        )
        with conn.cursor(row_factory=dict_row) as cur:
            rows = cur.execute(STATCAST_BATCH_QUERY if statcast else TRACKMAN_BATCH_QUERY, (batch_id,)).fetchall()
        if not rows:
            return 0
        if any(row["plate_plane_y_ft"] is None for row in rows):
            raise ValueError(f"core.source_spec에 배치 {batch_id}의 날짜에 맞는 {source} 측정 기준이 없습니다.")

        if statcast:
            pitches = [standardize_statcast(row, pitch_types, row["side_sign"]) for row in rows]
            games = [
                (str(r["game_pk"]), r["competition"], r["game_date"], r["home_team"], r["away_team"]) for r in rows
            ]
            people = [(str(r["pitcher"]), str(r["batter"]), standardize_hand(r["p_throws"])) for r in rows]
            trajectory_columns, vendor_z_column = STATCAST_TRAJECTORY, "plate_z"
            top_pct, bottom_pct = conn.execute(
                "SELECT top_pct, bottom_pct FROM core.abs_rule WHERE rule_id = 'mlb_2026'"
            ).fetchone()
            heights = [batter_height_cm(r["sz_top"], r["sz_bot"], r["game_date"], top_pct, bottom_pct) for r in rows]
        else:
            pitches = [standardize_trackman(row, pitch_types, row["side_sign"]) for row in rows]
            games = [(str(r["game_seq"]), "COLLEGE", None, None, None) for r in rows]
            people = [(r["pitcher_id"], r["batter_id"], standardize_hand(r["pitcher_throws"])) for r in rows]
            trajectory_columns, vendor_z_column = TRACKMAN_TRAJECTORY, "plate_loc_height"
            heights = [None] * len(rows)

        def column(name: str) -> np.ndarray:
            return np.array([row[name] for row in rows], dtype=float)  # None은 NaN이 된다

        locations = plate_location(
            [column(name) for name in trajectory_columns], column("plate_plane_y_ft"), column(vendor_z_column)
        )
        game_ids = upsert_games(conn, source, games)
        player_ids = upsert_players(conn, source, people)

        location_values = zip(*(values.tolist() for values in locations.values()), strict=True)
        columns = (
            *("source", "batch_id", "game_id", "pitcher_id", "batter_id"),
            *pitches[0],
            *locations,
            "batter_height_cm",
        )
        records = (
            (
                *(source, batch_id, game_ids[game[0]], player_ids[pitcher], player_ids[batter]),
                *pitch.values(),
                *(None if np.isnan(value) else value for value in location),
                height,
            )
            for game, (pitcher, batter, _), pitch, location, height in zip(
                games, people, pitches, location_values, heights, strict=True
            )
        )
        return merge_rows(conn, "core.fact_pitch", ("source", "source_pitch_key"), columns, records)


def upsert_games(conn: psycopg.Connection, source: str, games: Iterable[tuple]) -> dict[str, int]:
    """경기를 만들고 {벤더의 경기 ID: game_id}를 돌려준다."""
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO core.dim_game (source, source_game_id, competition, game_date, home_team, away_team)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (source, source_game_id) DO UPDATE SET
              competition = EXCLUDED.competition, game_date = EXCLUDED.game_date,
              home_team = EXCLUDED.home_team, away_team = EXCLUDED.away_team
            """,
            [(source, *game) for game in sorted(set(games), key=lambda game: game[0])],
        )
    return dict(
        conn.execute("SELECT source_game_id, game_id FROM core.dim_game WHERE source = %s", (source,)).fetchall()
    )


def upsert_players(
    conn: psycopg.Connection, source: str, people: Iterable[tuple[str, str, str | None]]
) -> dict[str, int]:
    """투수와 타자를 만들고 {벤더의 선수 ID: player_id}를 돌려준다. 모르는 값으로 아는 값을 지우지 않는다."""
    throws: dict[str, str | None] = {}
    for pitcher, batter, hand in people:
        throws[pitcher] = hand or throws.get(pitcher)
        throws.setdefault(batter, None)
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO core.dim_player AS p (source, source_player_id, throws) VALUES (%s, %s, %s)
            ON CONFLICT (source, source_player_id) DO UPDATE SET throws = COALESCE(EXCLUDED.throws, p.throws)
            """,
            [(source, player, hand) for player, hand in sorted(throws.items())],
        )
    return dict(
        conn.execute("SELECT source_player_id, player_id FROM core.dim_player WHERE source = %s", (source,)).fetchall()
    )


def fill_players(conn: psycopg.Connection, client: StatsApiClient) -> int:
    """이름이 없는 Statcast 선수만 Stats API로 채우고, 채운 선수 수를 돌려준다."""
    ids = conn.execute(
        "SELECT source_player_id FROM core.dim_player WHERE source = 'statcast' AND full_name IS NULL ORDER BY 1"
    ).fetchall()
    people = client.people(player_id for (player_id,) in ids)
    with conn.transaction(), conn.cursor() as cur:
        # 던지는 손은 실제 투구에서 확인한 값을 우선한다.
        cur.executemany(
            """
            UPDATE core.dim_player SET full_name = %s, throws = COALESCE(throws, %s), bats = %s
            WHERE source = 'statcast' AND source_player_id = %s
            """,
            [(*person, player_id) for player_id, person in people.items()],
        )
    if len(people) < len(ids):
        log.warning("Stats API에서 찾지 못한 선수: %d명", len(ids) - len(people))
    return len(people)


def fill_venues(conn: psycopg.Connection, client: StatsApiClient) -> int:
    """구장이 없는 Statcast 경기만 Stats API로 채우고, 채운 경기 수를 돌려준다. 한 달에 한 번씩 요청한다."""
    missing = """
        FROM core.dim_game WHERE source = 'statcast' AND venue_name IS NULL
    """
    total = conn.execute(f"SELECT count(*) {missing}").fetchone()[0]
    periods = conn.execute(
        f"""
        SELECT competition, min(game_date), max(game_date) {missing}
        GROUP BY competition, date_trunc('month', game_date) ORDER BY 2
        """
    ).fetchall()
    filled = 0
    for competition, start, end in periods:
        venues = client.venues(competition, start, end)
        filled += conn.execute(
            """
            UPDATE core.dim_game g SET venue_name = v.name
            FROM unnest(%s::text[], %s::text[]) AS v (source_game_id, name)
            WHERE g.source = 'statcast' AND g.source_game_id = v.source_game_id AND g.venue_name IS NULL
            """,
            (list(venues), list(venues.values())),
        ).rowcount
    if filled < total:
        log.warning("Stats API에서 구장을 찾지 못한 경기: %d개", total - filled)
    return filled
