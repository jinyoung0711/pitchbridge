"""Savant 수집 테스트. 서버와 시계를 가짜로 바꿔 네트워크 없이 확인한다."""

import gzip
import io
import urllib.error
from datetime import date
from http.client import IncompleteRead
from urllib.parse import parse_qs, urlsplit

import pytest

from pitchbridge.extract import polite_client
from pitchbridge.extract.savant import WBC_PITCHERS, SavantClient, daily_url, read_rows, wbc_url

DAY = date(2026, 9, 2)
HEADER = '\ufeff"game_pk","at_bat_number","pitch_number","game_date","pitcher","des"\n'
CSV = (HEADER + '"1","1","1","2026-09-02","7","줄바꿈이\n있는 설명"\n"1","1","2","2026-09-02","7",""').encode()
WBC_CSV = CSV.replace(b"2026-09-02", b"2026-03-08")


def http_error(code):
    return urllib.error.HTTPError("https://example.test", code, "error", {}, None)


@pytest.fixture
def server(monkeypatch):
    """responses에 넣은 순서대로 응답하고, 요청 시각과 쉰 시간을 기록하는 가짜 서버."""

    class Server:
        def __init__(self):
            self.responses, self.requested_at, self.sleeps = [], [], []
            self.now = 0.0

        def urlopen(self, request, timeout):
            self.requested_at.append(self.now)
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return io.BytesIO(response)

        def sleep(self, seconds):
            self.sleeps.append(seconds)
            self.now += seconds

    fake = Server()
    monkeypatch.setattr(polite_client.urllib.request, "urlopen", fake.urlopen)
    monkeypatch.setattr(polite_client.time, "sleep", fake.sleep)
    monkeypatch.setattr(polite_client.time, "monotonic", lambda: fake.now)
    return fake


def test_daily_url_requests_one_regular_season_day():
    query = parse_qs(urlsplit(daily_url(DAY)).query)
    assert query["game_date_gt"] == query["game_date_lt"] == ["2026-09-02"]
    assert query["hfGT"] == ["R|"]


def test_read_rows_handles_bom_and_newline_in_quotes():
    rows = read_rows(CSV)
    assert len(rows) == 2
    assert rows[0]["game_pk"] == "1"


def test_download_day_saves_original_bytes(server, tmp_path):
    server.responses = [CSV]
    path = SavantClient(tmp_path).download_day(DAY)
    assert path == tmp_path / "statcast" / "mlb" / "2026-09-02.csv.gz"
    assert gzip.decompress(path.read_bytes()) == CSV
    assert [p.name for p in path.parent.iterdir()] == [path.name]  # 임시 파일이 남지 않는다


def test_same_content_gives_same_file(server, tmp_path):
    server.responses = [CSV, CSV]
    first = SavantClient(tmp_path / "a").download_day(DAY)
    second = SavantClient(tmp_path / "b").download_day(DAY)
    assert first.read_bytes() == second.read_bytes()


def test_existing_file_is_not_requested_again(server, tmp_path):
    server.responses = [CSV]
    client = SavantClient(tmp_path)
    assert client.download_day(DAY) == client.download_day(DAY)
    assert len(server.requested_at) == 1


def test_waits_three_seconds_between_requests(server, tmp_path):
    next_day = CSV.replace(b"2026-09-02", b"2026-09-03")
    server.responses = [CSV, next_day]
    client = SavantClient(tmp_path)
    client.download_day(DAY)
    client.download_day(date(2026, 9, 3))
    assert server.requested_at == [0, 3]


@pytest.mark.parametrize("error", [http_error(503), http_error(429), TimeoutError(), IncompleteRead(b"")])
def test_temporary_error_is_retried(server, tmp_path, error):
    server.responses = [error, CSV]
    assert SavantClient(tmp_path).download_day(DAY).exists()
    assert server.sleeps == [3]


def test_gives_up_after_three_retries(server, tmp_path):
    server.responses = [http_error(503)] * 4
    with pytest.raises(urllib.error.HTTPError):
        SavantClient(tmp_path).download_day(DAY)
    assert server.sleeps == [3, 6, 12]
    assert list(tmp_path.iterdir()) == []


def test_permanent_error_is_not_retried(server, tmp_path):
    server.responses = [http_error(404)]
    with pytest.raises(urllib.error.HTTPError):
        SavantClient(tmp_path).download_day(DAY)
    assert len(server.requested_at) == 1


@pytest.mark.parametrize("body", [b"<html>error</html>", b"", CSV.replace(b"2026-09-02", b"2026-09-01")])
def test_wrong_response_is_not_saved(server, tmp_path, body):
    server.responses = [body]
    with pytest.raises(ValueError):
        SavantClient(tmp_path).download_day(DAY)
    assert list(tmp_path.iterdir()) == []


def test_wbc_url_has_wbc_flag_and_pitcher():
    query = parse_qs(urlsplit(wbc_url(808971)).query)
    assert query["wbc"] == ["true"]
    assert query["pitchers_lookup[]"] == ["808971"]
    assert query["hfGT"] == ["F|D|L|W|"]


def test_wbc_pitchers_in_plan():
    assert len(WBC_PITCHERS) == 14
    assert WBC_PITCHERS[808971] == "곽빈"


def test_download_wbc_pitcher_saves_original_bytes(server, tmp_path):
    server.responses = [WBC_CSV]
    path = SavantClient(tmp_path).download_wbc_pitcher(7)
    assert path == tmp_path / "statcast" / "wbc" / "7.csv.gz"
    assert gzip.decompress(path.read_bytes()) == WBC_CSV


@pytest.mark.parametrize(
    "body,message",
    [
        (CSV, "WBC 기간"),
        (WBC_CSV.replace(b'"7"', b'"8"'), "다른 투수"),
        (HEADER.encode(), "0건"),
    ],
    ids=["other_game", "other_pitcher", "empty"],
)
def test_wrong_wbc_response_is_not_saved(server, tmp_path, body, message):
    server.responses = [body]
    with pytest.raises(ValueError, match=message):
        SavantClient(tmp_path).download_wbc_pitcher(7)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.network
def test_real_day_row_count(tmp_path):
    path = SavantClient(tmp_path).download_day(date(2025, 9, 3))
    assert len(read_rows(gzip.decompress(path.read_bytes()))) == 4489
