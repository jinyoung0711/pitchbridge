"""REST API. 저장된 값을 읽기만 한다.

uvicorn pitchbridge.api.main:app
"""

import logging
from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated, Any, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, BaseModel

from pitchbridge.api import queries
from pitchbridge.db import connect, load_env_file

log = logging.getLogger(__name__)
load_env_file()
app = FastAPI(title="PitchBridge", description="표준화한 투구 데이터와 KBO ABS 재판정 결과")

# 측정 정밀도보다 긴 소수점은 보내지 않는다.
Measure = Annotated[float, AfterValidator(lambda value: round(value, 2))]


class PitchTypeSummary(BaseModel):
    pitch_type: str
    n: int
    avg_speed_kmh: Measure | None
    avg_spin_rpm: Measure | None
    avg_move_side_cm: Measure | None
    avg_move_vert_cm: Measure | None


class PitcherSummary(BaseModel):
    player_id: int
    full_name: str | None
    throws: str | None
    n: int
    pitch_types: list[PitchTypeSummary]


class Pitch(BaseModel):
    pitch_id: int
    pitcher_id: int
    batter_id: int
    inning: int | None
    balls: int | None
    strikes: int | None
    outs: int | None
    pitch_type: str
    pitch_call: str
    release_speed_kmh: Measure | None
    spin_rate_rpm: Measure | None
    move_side_cm: Measure | None
    move_vert_cm: Measure | None
    plate_x_front_cm: Measure | None
    plate_z_front_cm: Measure | None
    plate_x_mid_cm: Measure | None
    plate_z_mid_cm: Measure | None
    plate_z_back_cm: Measure | None


class GamePitches(BaseModel):
    game_id: int
    competition: str
    game_date: date | None
    home_team: str | None
    away_team: str | None
    venue_name: str | None
    pitches: list[Pitch]
    next_cursor: int | None  # 다음 요청의 cursor. 마지막 페이지면 null


class RuleResult(BaseModel):
    rule_id: str
    strikes: int


class AbsComparison(BaseModel):
    player_id: int
    full_name: str | None
    n: int  # 판정한 투구 수
    excluded: int  # 치지 않은 공이지만 타자 키나 공 위치를 몰라 판정하지 못한 투구 수
    base: RuleResult
    target: RuleResult
    ball_to_strike: int
    strike_to_ball: int


class QualityResult(BaseModel):
    result_id: int
    batch_id: int
    source: str
    partition_key: str
    check_name: str
    status: str
    metric_value: float | None
    threshold: float | None
    details: dict[str, Any]
    checked_at: datetime


def get_conn() -> Iterator[psycopg.Connection]:
    with connect() as conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


@app.exception_handler(psycopg.OperationalError)
def database_unavailable(request: Request, error: psycopg.OperationalError) -> JSONResponse:
    """DB에 연결할 수 없다. 접속 정보가 담길 수 있는 원문은 로그에만 남긴다."""
    log.error("DB 오류: %s", error)
    return JSONResponse({"detail": "데이터베이스에 연결할 수 없습니다."}, status_code=503)


def find_player(conn: psycopg.Connection, player_id: int) -> queries.Row:
    if player := queries.player(conn, player_id):
        return player
    raise HTTPException(404, f"선수 {player_id}이(가) 없습니다.")


@app.get("/health")
def health(conn: Conn) -> dict[str, str]:
    conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/pitchers/{player_id}/summary")
def pitcher_summary(player_id: int, conn: Conn) -> PitcherSummary:
    """구종별 투구 수, 평균 구속, 회전수, 무브먼트. 피치클록 위반처럼 실제로 던지지 않은 공은 뺀다."""
    player = find_player(conn, player_id)
    rows = queries.pitch_type_summary(conn, player_id)
    return PitcherSummary(**player, n=sum(row["n"] for row in rows), pitch_types=rows)


@app.get("/games/{game_id}/pitches")
def game_pitches(
    game_id: int,
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[int, Query(ge=0, description="이전 응답의 next_cursor")] = 0,
) -> GamePitches:
    """경기의 투구 목록을 나눠서 돌려준다. 던진 순서지만, 투수별로 수집한 WBC는 투수 단위로 묶여 나온다."""
    game = queries.game(conn, game_id)
    if game is None:
        raise HTTPException(404, f"경기 {game_id}이(가) 없습니다.")
    # 하나 더 조회해 다음 페이지가 있는지 확인한다.
    rows = queries.game_pitches(conn, game_id, cursor, limit + 1)
    page = rows[:limit]
    return GamePitches(**game, pitches=page, next_cursor=page[-1]["pitch_id"] if len(rows) > limit else None)


@app.get("/pitchers/{player_id}/abs")
def pitcher_abs(player_id: int, conn: Conn, base: str = "mlb_2026", target: str = "kbo_2026") -> AbsComparison:
    """치지 않은 공을 두 규정으로 다시 판정해 비교한다. 2026년 투구만 판정할 수 있다."""
    player = find_player(conn, player_id)
    rule_ids = queries.rule_ids(conn)
    if unknown := [rule for rule in (base, target) if rule not in rule_ids]:
        raise HTTPException(422, f"없는 규정: {', '.join(unknown)}. 쓸 수 있는 규정: {', '.join(rule_ids)}")
    result = queries.abs_comparison(conn, player_id, base, target)
    return AbsComparison(
        player_id=player_id,
        full_name=player["full_name"],
        n=result["n"],
        excluded=result["taken"] - result["n"],
        base=RuleResult(rule_id=base, strikes=result["base_strikes"]),
        target=RuleResult(rule_id=target, strikes=result["target_strikes"]),
        ball_to_strike=result["ball_to_strike"],
        strike_to_ball=result["strike_to_ball"],
    )


@app.get("/quality/results")
def quality_results(
    conn: Conn,
    status: Literal["PASS", "WARN", "FAIL"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[QualityResult]:
    """품질 검사 결과. 최근 것부터 돌려준다."""
    return queries.quality_results(conn, status, limit)
