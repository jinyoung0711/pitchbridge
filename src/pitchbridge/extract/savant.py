"""Baseball Savant에서 Statcast 원본 CSV를 받아 csv.gz로 보관한다."""

import csv
import io
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode

from pitchbridge.extract.raw_file import save_gzip

log = logging.getLogger(__name__)

DAILY_URL = "https://baseballsavant.mlb.com/statcast_search/csv"
USER_AGENT = "pitchbridge/0.1"
TIMEOUT_S = 90
REQUEST_INTERVAL_S = 3.0
MAX_RETRIES = 3
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
REQUIRED_COLUMNS = {"game_pk", "at_bat_number", "pitch_number", "game_date", "pitcher"}

WBC_URL = "https://baseballsavant.mlb.com/statcast-search-world-baseball-classic/csv"
WBC_MONTH = "2026-03"
WBC_PITCHERS = {
    808971: "곽빈",
    823559: "김택연",
    547943: "류현진",
    823561: "박영현",
    808970: "고우석",
    641540: "데인 더닝",
    823590: "유영찬",
    808978: "고영표",
    808984: "소형준",
    838333: "손주영",
    823568: "조병현",
    628359: "노경은",
    838331: "정우주",
    838342: "김영규",
}


def daily_url(day: date) -> str:
    """MLB 정규시즌 하루치 주소."""
    params = {
        "all": "true",
        "type": "details",
        "player_type": "pitcher",
        "hfGT": "R|",
        "game_date_gt": day.isoformat(),
        "game_date_lt": day.isoformat(),
    }
    return f"{DAILY_URL}?{urlencode(params)}"


def wbc_url(pitcher_id: int) -> str:
    """WBC 2026에서 투수 한 명이 던진 공 전체의 주소."""
    params = {
        "hfGT": "F|D|L|W|",
        "hfSea": "2026|",
        "player_type": "pitcher",
        "pitchers_lookup[]": pitcher_id,
        "group_by": "name",
        "min_pitches": 0,
        "min_results": 0,
        "min_pas": 0,
        "sort_col": "pitches",
        "sort_order": "desc",
        "type": "details",
        "all": "true",
        "minors": "false",
        "wbc": "true",  # 빠지면 오류 없이 다른 경기 데이터가 내려온다
    }
    return f"{WBC_URL}?{urlencode(params)}"


def check_day(rows: list[dict[str, str]], day: date) -> None:
    wrong_dates = {row["game_date"] for row in rows} - {day.isoformat()}
    if wrong_dates:
        raise ValueError(f"{day}을 요청했는데 다른 날짜가 왔습니다: {sorted(wrong_dates)[:5]}")


def check_wbc(rows: list[dict[str, str]], pitcher_id: int) -> None:
    if not rows:
        raise ValueError(f"투수 {pitcher_id}의 WBC 투구가 0건입니다.")
    wrong_dates = {row["game_date"] for row in rows if not row["game_date"].startswith(f"{WBC_MONTH}-")}
    if wrong_dates:
        raise ValueError(f"WBC 기간({WBC_MONTH})이 아닌 날짜가 왔습니다: {sorted(wrong_dates)[:5]}")
    wrong_pitchers = {row["pitcher"] for row in rows} - {str(pitcher_id)}
    if wrong_pitchers:
        raise ValueError(f"투수 {pitcher_id}을 요청했는데 다른 투수가 왔습니다: {sorted(wrong_pitchers)[:5]}")


def read_rows(body: bytes) -> list[dict[str, str]]:
    """CSV 본문을 읽는다. 오류 페이지처럼 투구 CSV가 아니면 ValueError."""
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline=""))
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"투구 CSV가 아닙니다. 없는 컬럼: {sorted(missing)}")
    return list(reader)


class SavantClient:
    """요청을 하나씩 보내고, 요청 사이에 최소 3초를 쉰다."""

    def __init__(self, raw_dir: Path):
        self.raw_dir = raw_dir
        self._last_request_at: float | None = None

    def download_day(self, day: date) -> Path:
        """MLB 정규시즌 하루치 원본의 경로를 돌려준다."""
        path = self.raw_dir / "statcast" / "mlb" / f"{day.isoformat()}.csv.gz"
        return self._download(path, daily_url(day), lambda rows: check_day(rows, day))

    def download_wbc_pitcher(self, pitcher_id: int) -> Path:
        """WBC 2026 투수 한 명의 원본 경로를 돌려준다."""
        path = self.raw_dir / "statcast" / "wbc" / f"{pitcher_id}.csv.gz"
        return self._download(path, wbc_url(pitcher_id), lambda rows: check_wbc(rows, pitcher_id))

    def _download(self, path: Path, url: str, check: Callable[[list[dict[str, str]]], None]) -> Path:
        """이미 받은 원본이 있으면 요청하지 않는다. 검사를 통과한 응답만 저장한다."""
        if path.exists():
            log.info("이미 받은 원본 사용: %s", path)
            return path
        body = self.fetch(url)
        rows = read_rows(body)
        check(rows)
        save_gzip(path, body)
        log.info("저장: %s (%d행)", path, len(rows))
        return path

    def fetch(self, url: str) -> bytes:
        """일시적인 오류면 3번까지 다시 시도한다. 대기 시간은 3초, 6초, 12초로 늘린다."""
        attempt = 0
        while True:
            try:
                return self._request_once(url)
            except (OSError, HTTPException) as error:
                # HTTPError와 시간 초과는 모두 OSError의 하위 클래스다.
                permanent = isinstance(error, urllib.error.HTTPError) and error.code not in RETRYABLE_STATUS
                if permanent or attempt == MAX_RETRIES:
                    raise
                delay_s = REQUEST_INTERVAL_S * 2**attempt
                attempt += 1
                log.warning("요청 실패(%s), %.0f초 뒤 재시도 %d/%d", error, delay_s, attempt, MAX_RETRIES)
                time.sleep(delay_s)

    def _request_once(self, url: str) -> bytes:
        if self._last_request_at is not None:
            remaining_s = self._last_request_at + REQUEST_INTERVAL_S - time.monotonic()
            if remaining_s > 0:
                time.sleep(remaining_s)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                return response.read()
        finally:
            self._last_request_at = time.monotonic()
