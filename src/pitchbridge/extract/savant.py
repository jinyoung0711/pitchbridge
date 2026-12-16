"""Baseball Savant에서 Statcast 원본 CSV를 받아 csv.gz로 보관한다."""

import csv
import gzip
import io
import logging
import time
import urllib.error
import urllib.request
from datetime import date
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlencode

log = logging.getLogger(__name__)

DAILY_URL = "https://baseballsavant.mlb.com/statcast_search/csv"
USER_AGENT = "pitchbridge/0.1"
TIMEOUT_S = 90
REQUEST_INTERVAL_S = 3.0
MAX_RETRIES = 3
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
REQUIRED_COLUMNS = {"game_pk", "at_bat_number", "pitch_number", "game_date"}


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


def read_rows(body: bytes) -> list[dict[str, str]]:
    """CSV 본문을 읽는다. 오류 페이지처럼 투구 CSV가 아니면 ValueError."""
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline=""))
    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"투구 CSV가 아닙니다. 없는 컬럼: {sorted(missing)}")
    return list(reader)


def save_gzip(path: Path, body: bytes) -> None:
    """임시 파일에 쓴 뒤 이름을 바꾼다. 중간에 멈춰도 깨진 원본이 남지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # mtime=0: 내용이 같으면 압축 파일의 sha256도 같다.
    tmp.write_bytes(gzip.compress(body, mtime=0))
    tmp.replace(path)


class SavantClient:
    """요청을 하나씩 보내고, 요청 사이에 최소 3초를 쉰다."""

    def __init__(self, raw_dir: Path):
        self.raw_dir = raw_dir
        self._last_request_at: float | None = None

    def download_day(self, day: date) -> Path:
        """하루치 원본의 경로를 돌려준다. 이미 받은 원본이 있으면 요청하지 않는다."""
        path = self.raw_dir / "statcast" / "mlb" / f"{day.isoformat()}.csv.gz"
        if path.exists():
            log.info("이미 받은 원본 사용: %s", path)
            return path

        body = self.fetch(daily_url(day))
        rows = read_rows(body)
        wrong_dates = {row["game_date"] for row in rows} - {day.isoformat()}
        if wrong_dates:
            raise ValueError(f"{day}을 요청했는데 다른 날짜가 왔습니다: {sorted(wrong_dates)[:5]}")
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
