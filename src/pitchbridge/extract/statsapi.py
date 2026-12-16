"""MLB Stats API에서 선수와 경기 정보를 받는다. ID는 Statcast와 같다."""

import json
from collections.abc import Iterable
from datetime import date
from itertools import batched
from typing import NamedTuple
from urllib.parse import urlencode

from pitchbridge.extract.polite_client import PoliteClient

BASE_URL = "https://statsapi.mlb.com/api/v1"
PEOPLE_PER_REQUEST = 100
SPORT_IDS = {"MLB": 1, "WBC": 51}


class Person(NamedTuple):
    full_name: str
    throws: str | None
    bats: str | None


class StatsApiClient(PoliteClient):
    def people(self, player_ids: Iterable[str]) -> dict[str, Person]:
        """{선수 ID: 이름과 손}. API가 모르는 ID는 결과에 없다."""
        found = {}
        for ids in batched(player_ids, PEOPLE_PER_REQUEST):
            body = self._get("people", personIds=",".join(ids), fields="people,id,fullName,pitchHand,batSide,code")
            for person in body["people"]:
                found[str(person["id"])] = Person(
                    person["fullName"], person.get("pitchHand", {}).get("code"), person.get("batSide", {}).get("code")
                )
        return found

    def venues(self, competition: str, start: date, end: date) -> dict[str, str]:
        """기간 안의 {경기 ID: 구장 이름}. 순연된 경기는 실제로 열린 날의 기록만 쓴다."""
        body = self._get(
            "schedule",
            sportId=SPORT_IDS[competition],
            startDate=start.isoformat(),
            endDate=end.isoformat(),
            fields="dates,games,gamePk,venue,name,status,detailedState",
        )
        return {
            str(game["gamePk"]): game["venue"]["name"]
            for day in body["dates"]
            for game in day["games"]
            if game["status"]["detailedState"] != "Postponed"
        }

    def _get(self, path: str, **params) -> dict:
        return json.loads(self.fetch(f"{BASE_URL}/{path}?{urlencode(params)}"))
