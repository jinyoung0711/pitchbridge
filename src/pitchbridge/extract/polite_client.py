"""서버에 부담을 주지 않는 HTTP 클라이언트."""

import logging
import time
import urllib.error
import urllib.request
from http.client import HTTPException

log = logging.getLogger(__name__)

USER_AGENT = "pitchbridge/0.1"
TIMEOUT_S = 90
REQUEST_INTERVAL_S = 3.0
MAX_RETRIES = 3
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class PoliteClient:
    """요청을 하나씩 보내고, 요청 사이에 최소 3초를 쉰다."""

    def __init__(self):
        self._last_request_at: float | None = None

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
