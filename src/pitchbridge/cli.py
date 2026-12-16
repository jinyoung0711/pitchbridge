"""파이프라인 실행 명령.

python -m pitchbridge.cli run --source statcast --date 2026-09-02
python -m pitchbridge.cli run --source statcast --date 2026-09-01 --end-date 2026-09-30
python -m pitchbridge.cli run --source wbc --pitcher 808971
python -m pitchbridge.cli run --source trackman --file data/raw/trackman/Track_Combo.csv
python -m pitchbridge.cli enrich
"""

import argparse
import gzip
import hashlib
import logging
from collections.abc import Callable, Sequence
from datetime import date, timedelta
from pathlib import Path

import psycopg

from pitchbridge.db import connect, load_env_file
from pitchbridge.extract import savant, trackman
from pitchbridge.extract.savant import SavantClient
from pitchbridge.extract.statsapi import StatsApiClient
from pitchbridge.load import (
    STATCAST_KEY,
    fill_players,
    fill_venues,
    load_core,
    register_batch,
    set_batch_status,
    stage_statcast,
    stage_trackman,
)
from pitchbridge.quality import check_batch, check_raw, raise_on_fail, record_results

log = logging.getLogger(__name__)

RAW_DIR = Path("data/raw")


def load_raw_file(
    conn: psycopg.Connection,
    path: Path,
    source: str,
    partition_key: str,
    read: Callable[[bytes], list[dict[str, str]]],
    stage: Callable[[psycopg.Connection, int, list[dict[str, str]]], int],
    key: Sequence[str],
    dates: tuple[date, date] | None,
) -> int:
    """보관한 원본 하나를 stg와 core에 적재하고 검사한다. 실패해도 수집 이력과 검사 결과는 남는다.

    core는 별도 트랜잭션이라, 표준화나 검사에 실패하면 core만 되돌리고 stg는 원인을 찾을 수 있게 남긴다.
    """
    body = gzip.decompress(path.read_bytes())
    rows = read(body)
    # 압축 방식과 상관없이 내용이 같으면 같은 배치가 되도록 압축을 푼 내용으로 계산한다.
    sha256 = hashlib.sha256(body).hexdigest()
    batch_id = register_batch(conn, source, partition_key, path.as_posix(), sha256, len(rows))
    results = []
    try:
        results += check_raw(rows, key, dates)
        raise_on_fail(results)
        with conn.transaction():
            staged = stage(conn, batch_id, rows)
            set_batch_status(conn, batch_id, "STAGED")
        with conn.transaction():
            load_core(conn, source, batch_id)
            results += check_batch(conn, source, batch_id, len(rows))
            raise_on_fail(results)
            set_batch_status(conn, batch_id, "LOADED")
    except Exception:
        set_batch_status(conn, batch_id, "FAILED")
        raise
    finally:
        record_results(conn, batch_id, results)
    log.info("적재: %s, 배치 %d, %d행", partition_key, batch_id, staged)
    return staged


def load_statcast_file(
    conn: psycopg.Connection, path: Path, partition_key: str, competition: str, dates: tuple[date, date]
) -> int:
    def stage(conn, batch_id, rows):
        return stage_statcast(conn, batch_id, competition, rows)

    return load_raw_file(conn, path, "statcast", partition_key, savant.read_rows, stage, STATCAST_KEY, dates)


def load_trackman_file(conn: psycopg.Connection, path: Path) -> int:
    return load_raw_file(
        conn, path, "trackman", "track_combo_v3", trackman.read_rows, stage_trackman, ("game_seq", "PitchNo"), None
    )


def run_days(conn: psycopg.Connection, client: SavantClient, start: date, end: date) -> list[date]:
    """하루씩 수집하고 적재한다. 하루가 실패해도 나머지는 계속하고, 실패한 날짜를 돌려준다."""
    failed = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        try:
            load_statcast_file(conn, client.download_day(day), f"mlb/{day}", "MLB", (day, day))
        except Exception:
            log.exception("실패: %s", day)
            failed.append(day)
    return failed


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="pitchbridge")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("enrich", help="비어 있는 선수 이름과 구장을 MLB Stats API로 채운다")
    run = commands.add_parser("run", help="수집하고 적재한다")
    run.add_argument("--source", required=True, choices=["statcast", "wbc", "trackman"])
    run.add_argument("--date", type=date.fromisoformat, help="statcast: 경기 날짜 (YYYY-MM-DD)")
    run.add_argument("--end-date", type=date.fromisoformat, help="statcast: 기간의 마지막 날짜. 없으면 하루만 실행")
    run.add_argument("--pitcher", type=int, help="wbc: 투수 ID")
    run.add_argument("--file", type=Path, help="trackman: 내려받은 Track_Combo.csv")
    args = parser.parse_args(argv)
    if args.command == "enrich":
        return args
    given = {name for name in ("date", "end_date", "pitcher", "file") if getattr(args, name) is not None}
    required, allowed = {
        "statcast": ({"date"}, {"date", "end_date"}),
        "wbc": ({"pitcher"}, {"pitcher"}),
        "trackman": ({"file"}, {"file"}),
    }[args.source]
    if not required <= given <= allowed:
        options = ", ".join(f"--{name.replace('_', '-')}" for name in sorted(allowed))
        run.error(f"--source {args.source}에 쓰는 옵션: {options}")
    if args.source == "statcast":
        args.end_date = args.end_date or args.date
        if args.end_date < args.date:
            run.error("--end-date가 --date보다 빠릅니다.")
    return args


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_env_file()
    if args.command == "enrich":
        with connect() as conn:
            stats = StatsApiClient()
            log.info("채움: 선수 %d명, 구장 %d경기", fill_players(conn, stats), fill_venues(conn, stats))
        return

    client = SavantClient(RAW_DIR)
    failed = []
    with connect() as conn:
        if args.source == "statcast":
            failed = run_days(conn, client, args.date, args.end_date)
        elif args.source == "wbc":
            path = client.download_wbc_pitcher(args.pitcher)
            load_statcast_file(conn, path, f"wbc/{args.pitcher}", "WBC", savant.WBC_PERIOD)
        else:
            load_trackman_file(conn, trackman.register_track_combo(args.file, RAW_DIR))
    if failed:
        raise SystemExit(f"실패한 날짜 {len(failed)}일: {', '.join(map(str, failed))}. 같은 명령을 다시 실행하세요.")


if __name__ == "__main__":
    main()
