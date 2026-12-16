"""배치의 품질을 검사한다. FAIL이면 core에 남기지 않고, WARN이면 기록만 한다.

임계값을 통과시키려고 올리지 않는다. 데이터나 코드의 원인을 먼저 찾는다.
"""

import logging
from collections import Counter
from collections.abc import Sequence
from datetime import date
from typing import Any, NamedTuple

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from pitchbridge.standardize import FT_TO_CM, HEIGHT_ZONE_FROM, MPH_TO_KMH

log = logging.getLogger(__name__)

# 측정면이 맞으면 오차 중앙값이 약 0.0025ft, 틀리면 약 0.08ft다. 그 사이에서 정했다.
MAX_MEDIAN_RESIDUAL_CM = 0.02 * FT_TO_CM
MAX_PITCH_RESIDUAL_CM = 0.05 * FT_TO_CM
MAX_MISSING_RATIO = 0.01
MIN_SPEED_KMH = 40 * MPH_TO_KMH
MAX_SPEED_KMH = 110 * MPH_TO_KMH


class CheckResult(NamedTuple):
    check_name: str
    status: str
    metric_value: float | None
    threshold: float | None
    details: dict[str, Any]


class QualityError(Exception):
    """FAIL인 검사가 있어 적재를 멈춘다."""


def judge(name: str, metric: float, limit: float, on_bad: str, **details) -> CheckResult:
    """측정값이 기준을 넘으면 on_bad(FAIL 또는 WARN), 아니면 PASS."""
    return CheckResult(name, "PASS" if metric <= limit else on_bad, metric, limit, details)


def check_raw(rows: Sequence[dict[str, str]], key: Sequence[str], dates: tuple[date, date] | None) -> list[CheckResult]:
    """적재 전에 원본을 검사한다. 날짜가 익명화된 TrackMan은 dates가 None이며 날짜를 검사하지 않는다."""
    counts = Counter(tuple(row[column] for column in key) for row in rows)
    duplicates = ["-".join(values) for values, count in counts.items() if count > 1]
    results = [judge("duplicate_key", len(rows) - len(counts), 0, "FAIL", examples=duplicates[:5])]
    if dates is not None:
        start, end = (day.isoformat() for day in dates)
        wrong = [row["game_date"] for row in rows if not start <= row["game_date"] <= end]
        results.append(
            judge("game_date", len(wrong), 0, "FAIL", expected=[start, end], examples=sorted(set(wrong))[:5])
        )
    return results


def check_batch(conn: psycopg.Connection, source: str, batch_id: int, raw_row_count: int) -> list[CheckResult]:
    """core에 적재한 배치를 검사한다. 커밋하기 전에 같은 트랜잭션에서 부른다."""
    with conn.cursor(row_factory=dict_row) as cur:
        fact = cur.execute(
            """
            SELECT count(*) AS n,
                   count(*) FILTER (WHERE pitch_call <> 'NO_PITCH') AS thrown,
                   count(*) FILTER (WHERE pitch_call <> 'NO_PITCH' AND plate_z_mid_cm IS NULL) AS untracked,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY plate_residual_cm) AS median_residual_cm,
                   max(plate_residual_cm)::float8 AS max_residual_cm,
                   count(*) FILTER (WHERE plate_residual_cm > %(max_residual)s) AS large_residual,
                   min(release_speed_kmh)::float8 AS min_speed_kmh,
                   max(release_speed_kmh)::float8 AS max_speed_kmh,
                   count(*) FILTER (WHERE release_speed_kmh NOT BETWEEN %(min_speed)s AND %(max_speed)s) AS odd_speed
            FROM core.fact_pitch WHERE batch_id = %(batch_id)s
            """,
            {
                "batch_id": batch_id,
                "max_residual": MAX_PITCH_RESIDUAL_CM,
                "min_speed": MIN_SPEED_KMH,
                "max_speed": MAX_SPEED_KMH,
            },
        ).fetchone()

    results = [
        judge("row_count", abs(raw_row_count - fact["n"]), 0, "FAIL", raw=raw_row_count, loaded=fact["n"]),
        _check_trajectory(fact["median_residual_cm"], fact["thrown"]),
        judge("pitch_residual", fact["large_residual"], 0, "WARN", max_cm=fact["max_residual_cm"]),
        judge(
            *("missing_tracking", fact["untracked"] / fact["thrown"] if fact["thrown"] else 0.0),
            *(MAX_MISSING_RATIO, "WARN"),
            missing=fact["untracked"],
            thrown=fact["thrown"],
        ),
        judge(
            *("speed_range", fact["odd_speed"], 0, "WARN"),
            min_kmh=fact["min_speed_kmh"],
            max_kmh=fact["max_speed_kmh"],
        ),
        _check_pitch_types(conn, source, batch_id),
    ]
    if source == "statcast":
        results.append(_check_batter_height(conn, batch_id))
    return results


def _check_trajectory(median_cm: float | None, thrown: int) -> CheckResult:
    """벤더가 재는 면을 바꾸면 여기서 걸린다. 던진 공이 있는데 오차를 하나도 못 구하면 통과시키지 않는다."""
    name = "trajectory_median"
    if median_cm is None:
        status = "FAIL" if thrown else "PASS"
        return CheckResult(name, status, None, MAX_MEDIAN_RESIDUAL_CM, {"reason": "궤적이 있는 투구가 없음"})
    return judge(name, median_cm, MAX_MEDIAN_RESIDUAL_CM, "FAIL", median_ft=median_cm / FT_TO_CM)


def _check_pitch_types(conn: psycopg.Connection, source: str, batch_id: int) -> CheckResult:
    raw_codes = {
        "statcast": "SELECT pitch_type AS raw_code FROM stg.statcast_pitch WHERE batch_id = %s",
        "trackman": "SELECT auto_pitch_type AS raw_code FROM stg.trackman_pitch WHERE batch_id = %s",
    }[source]
    codes = dict(
        conn.execute(
            f"""
            SELECT raw_code, count(*) FROM ({raw_codes}) s
            WHERE raw_code IS NOT NULL
              AND NOT EXISTS (SELECT FROM core.pitch_type_map m WHERE m.source = %s AND m.raw_code = s.raw_code)
            GROUP BY raw_code ORDER BY raw_code
            """,
            (batch_id, source),
        ).fetchall()
    )
    return judge("unmapped_pitch_type", sum(codes.values()), 0, "WARN", codes=codes)


def _check_batter_height(conn: psycopg.Connection, batch_id: int) -> CheckResult:
    """존 값은 있는데 상단과 하단이 서로 다른 키를 가리켜 키를 구하지 못한 투구 수."""
    (count,) = conn.execute(
        """
        SELECT count(*)
        FROM stg.statcast_pitch s
        JOIN core.fact_pitch f
          ON f.source = 'statcast'
         AND f.source_pitch_key = concat_ws('-', s.game_pk, s.at_bat_number, s.pitch_number)
        WHERE s.batch_id = %s AND s.game_date >= %s
          AND s.sz_top IS NOT NULL AND s.sz_bot IS NOT NULL AND f.batter_height_cm IS NULL
        """,
        (batch_id, HEIGHT_ZONE_FROM),
    ).fetchone()
    return judge("batter_height", count, 0, "WARN")


def raise_on_fail(results: Sequence[CheckResult]) -> None:
    failed = [f"{r.check_name}={r.metric_value} (기준 {r.threshold})" for r in results if r.status == "FAIL"]
    if failed:
        raise QualityError(f"품질 검사 실패: {', '.join(failed)}")


def record_results(conn: psycopg.Connection, batch_id: int, results: Sequence[CheckResult]) -> None:
    """검사할 때마다 새로 쌓는다. 실패했던 기록도 이력으로 남는다."""
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO ops.dq_result (batch_id, check_name, status, metric_value, threshold, details)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            [(batch_id, *result[:4], Jsonb(result.details)) for result in results],
        )
    for result in results:
        if result.status != "PASS":
            log.warning("품질 %s: %s=%s %s", result.status, result.check_name, result.metric_value, result.details)
