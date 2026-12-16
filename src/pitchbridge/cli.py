"""파이프라인 실행 명령.

python -m pitchbridge.cli run --source statcast --date 2026-09-02
python -m pitchbridge.cli run --source statcast --date 2026-09-01 --end-date 2026-09-30
python -m pitchbridge.cli run --source statcast --date 2026-09-02 --step fetch    (stage, core)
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
from typing import NamedTuple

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


class RawFile(NamedTuple):
    """보관한 원본 하나와 그것을 읽고 적재하는 방법."""

    path: Path
    source: str
    partition_key: str
    read: Callable[[bytes], list[dict[str, str]]]
    stage: Callable[[psycopg.Connection, int, list[dict[str, str]]], int]
    key: Sequence[str]
    dates: tuple[date, date] | None  # 날짜가 익명화된 TrackMan은 None


def statcast_file(path: Path, partition_key: str, competition: str, dates: tuple[date, date]) -> RawFile:
    def stage(conn, batch_id, rows):
        return stage_statcast(conn, batch_id, competition, rows)

    return RawFile(path, "statcast", partition_key, savant.read_rows, stage, STATCAST_KEY, dates)


def trackman_file(path: Path) -> RawFile:
    key = ("game_seq", "PitchNo")
    return RawFile(path, "trackman", "track_combo_v3", trackman.read_rows, stage_trackman, key, None)


def run_steps(conn: psycopg.Connection, raw: RawFile, steps: Sequence[str] = ("stage", "core")) -> int:
    """원본 하나를 적재하고 검사한다. 실패해도 수집 이력과 검사 결과는 남는다.

    stage와 core는 별도 트랜잭션이라, 표준화나 검사에 실패하면 core만 되돌리고 stg는 원인을 찾을 수 있게 남긴다.
    표준화, 검사, 공개는 나누지 않는다. 나누면 검사하지 않은 데이터가 core에 보이는 순간이 생긴다.
    """
    body = gzip.decompress(raw.path.read_bytes())
    rows = raw.read(body)
    # 압축 방식과 상관없이 내용이 같으면 같은 배치가 되도록 압축을 푼 내용으로 계산한다.
    sha256 = hashlib.sha256(body).hexdigest()
    batch_id = register_batch(conn, raw.source, raw.partition_key, raw.path.as_posix(), sha256, len(rows))
    results = []
    try:
        if "stage" in steps:
            results += check_raw(rows, raw.key, raw.dates)
            raise_on_fail(results)
            with conn.transaction():
                raw.stage(conn, batch_id, rows)
                set_batch_status(conn, batch_id, "STAGED")
        if "core" in steps:
            with conn.transaction():
                load_core(conn, raw.source, batch_id)
                # stg에 적재하지 않은 배치라면 행 수 검사에서 걸린다.
                results += check_batch(conn, raw.source, batch_id, len(rows))
                raise_on_fail(results)
                set_batch_status(conn, batch_id, "LOADED")
    except Exception:
        set_batch_status(conn, batch_id, "FAILED")
        raise
    finally:
        record_results(conn, batch_id, results)
    log.info("완료(%s): %s, 배치 %d, %d행", ", ".join(steps), raw.partition_key, batch_id, len(rows))
    return len(rows)


def run_days(
    conn: psycopg.Connection,
    client: SavantClient,
    start: date,
    end: date,
    steps: Sequence[str] = ("stage", "core"),
) -> list[date]:
    """하루씩 실행한다. 하루가 실패해도 나머지는 계속하고, 실패한 날짜를 돌려준다."""
    failed = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        try:
            run_steps(conn, statcast_file(client.download_day(day), f"mlb/{day}", "MLB", (day, day)), steps)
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
    run.add_argument(
        "--step", choices=["fetch", "stage", "core"], help="statcast: 한 단계만 실행. 없으면 전부 (Airflow에서 사용)"
    )
    args = parser.parse_args(argv)
    if args.command == "enrich":
        return args
    given = {name for name in ("date", "end_date", "pitcher", "file", "step") if getattr(args, name) is not None}
    required, allowed = {
        "statcast": ({"date"}, {"date", "end_date", "step"}),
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
    if args.source == "statcast" and args.step == "fetch":
        for offset in range((args.end_date - args.date).days + 1):
            client.download_day(args.date + timedelta(days=offset))
        return

    failed = []
    with connect() as conn:
        if args.source == "statcast":
            steps = (args.step,) if args.step else ("stage", "core")
            failed = run_days(conn, client, args.date, args.end_date, steps)
        elif args.source == "wbc":
            path = client.download_wbc_pitcher(args.pitcher)
            run_steps(conn, statcast_file(path, f"wbc/{args.pitcher}", "WBC", savant.WBC_PERIOD))
        else:
            run_steps(conn, trackman_file(trackman.register_track_combo(args.file, RAW_DIR)))
    if failed:
        raise SystemExit(f"실패한 날짜 {len(failed)}일: {', '.join(map(str, failed))}. 같은 명령을 다시 실행하세요.")


if __name__ == "__main__":
    main()
