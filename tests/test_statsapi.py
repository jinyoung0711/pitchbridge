"""Stats API 테스트. 실제 응답과 같은 모양의 작은 JSON을 쓴다."""

import json
from datetime import date
from urllib.parse import parse_qs, urlsplit

from pitchbridge.extract.statsapi import Person, StatsApiClient
from pitchbridge.load import fill_players, fill_venues

PEOPLE = {
    "people": [
        {"id": 7, "fullName": "Been Gwak", "pitchHand": {"code": "R"}, "batSide": {"code": "R"}},
        {"id": 8, "fullName": "No Hand"},
    ]
}


def game(pk, venue, state="Final"):
    return {"gamePk": pk, "venue": {"name": venue}, "status": {"detailedState": state}}


SCHEDULE = {
    "dates": [
        {"games": [game(1, "Old Park", "Postponed"), game(2, "Tokyo Dome")]},
        {"games": [game(1, "New Park"), game(3, "Unused Park"), game(2, "Wrong Park", "Postponed")]},
    ]
}


class FakeApi(StatsApiClient):
    def __init__(self, *responses):
        super().__init__()
        self.responses, self.queries = list(responses), []

    def fetch(self, url):
        self.queries.append({name: values[0] for name, values in parse_qs(urlsplit(url).query).items()})
        return json.dumps(self.responses.pop(0)).encode()


def test_people_are_requested_100_at_a_time():
    api = FakeApi(PEOPLE, {"people": []})
    people = api.people(str(i) for i in range(101))
    assert [len(query["personIds"].split(",")) for query in api.queries] == [100, 1]
    assert people == {"7": Person("Been Gwak", "R", "R"), "8": Person("No Hand", None, None)}


def test_venues_skip_postponed_games():
    api = FakeApi(SCHEDULE)
    venues = api.venues("WBC", date(2026, 3, 1), date(2026, 3, 31))
    assert venues == {"1": "New Park", "2": "Tokyo Dome", "3": "Unused Park"}
    assert api.queries[0]["sportId"] == "51"


def test_fill_players_requests_only_missing_names(conn):
    conn.execute(
        """
        INSERT INTO core.dim_player (source, source_player_id, full_name, throws) VALUES
        ('statcast', '7', NULL, 'L'), ('statcast', '8', NULL, NULL), ('statcast', '9', 'Known', 'R'),
        ('trackman', '7', NULL, NULL)
        """
    )
    api = FakeApi(PEOPLE)
    assert fill_players(conn, api) == 2
    assert api.queries[0]["personIds"] == "7,8"
    rows = conn.execute(
        "SELECT source, source_player_id, full_name, throws, bats FROM core.dim_player ORDER BY 1, 2"
    ).fetchall()
    assert rows == [
        ("statcast", "7", "Been Gwak", "L", "R"),  # 투구에서 확인한 손을 유지한다
        ("statcast", "8", "No Hand", None, None),
        ("statcast", "9", "Known", "R", None),
        ("trackman", "7", None, None, None),
    ]
    assert fill_players(conn, FakeApi()) == 0  # 두 번째는 요청하지 않는다


def test_fill_venues_requests_once_per_month(conn):
    conn.execute(
        """
        INSERT INTO core.dim_game (source, source_game_id, competition, game_date) VALUES
        ('statcast', '1', 'MLB', '2026-09-01'), ('statcast', '2', 'MLB', '2026-09-30'),
        ('statcast', '4', 'WBC', '2026-03-08'), ('trackman', '1', 'COLLEGE', NULL)
        """
    )
    api = FakeApi({"dates": []}, SCHEDULE)
    assert fill_venues(conn, api) == 2
    assert [(q["sportId"], q["startDate"], q["endDate"]) for q in api.queries] == [
        ("51", "2026-03-08", "2026-03-08"),
        ("1", "2026-09-01", "2026-09-30"),
    ]
    rows = conn.execute("SELECT source, source_game_id, venue_name FROM core.dim_game ORDER BY 1, 2").fetchall()
    assert rows == [
        ("statcast", "1", "New Park"),
        ("statcast", "2", "Tokyo Dome"),
        ("statcast", "4", None),
        ("trackman", "1", None),
    ]
