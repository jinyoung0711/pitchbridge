"""make demo의 마지막 단계. 적재한 데이터로 API를 호출해 결과를 보여 준다."""

import json
import os
from urllib.request import urlopen

from pitchbridge.db import connect, load_env_file

GWAK = "808971"


def main() -> None:
    load_env_file()
    api_url = os.environ.get("API_URL", "http://localhost:8000")
    with connect() as conn:
        (pitcher_id,) = conn.execute(
            "SELECT player_id FROM core.dim_player WHERE source = 'statcast' AND source_player_id = %s", (GWAK,)
        ).fetchone()
        (game_id,) = conn.execute("SELECT min(game_id) FROM core.dim_game WHERE game_date = '2026-09-02'").fetchone()
    for path in (
        "/health",
        f"/pitchers/{pitcher_id}/summary",
        f"/pitchers/{pitcher_id}/abs?base=mlb_2026&target=kbo_2026",
        f"/games/{game_id}/pitches?limit=1",
        "/quality/results?limit=1",
    ):
        with urlopen(api_url + path, timeout=10) as response:
            body = json.load(response)
        print(f"\nGET {path}\n{json.dumps(body, ensure_ascii=False, indent=2)}")
    print("\nAPI 문서: http://localhost:8000/docs")


if __name__ == "__main__":
    main()
