"""파이프라인 실행 명령.

python -m pitchbridge.cli run --source statcast --date 2026-09-02
python -m pitchbridge.cli run --source statcast --date 2026-09-01 --end-date 2026-09-30
python -m pitchbridge.cli run --source wbc --pitcher 808971
"""

import argparse
import gzip
import hashlib
import logging
from collections.abc import Sequence
from datetime import date, timedelta
from pathlib import Path

import psycopg

from pitchbridge.db import connect, load_env_file
from pitchbridge.extract.savant import SavantClient, read_rows
from pitchbridge.load import register_batch, set_batch_status, stage_statcast

log = logging.getLogger(__name__)

RAW_DIR = Path("data/raw")


def load_statcast_file(conn: psycopg.Connection, path: Path, partition_key: str, competition: str) -> int:
    """보관한 원본 하나를 stg에 적재한다. 실패해도 수집 이력은 FAILED로 남는다."""
    body = gzip.decompress(path.read_bytes())
    rows = read_rows(body)
    # 압축 방식과 상관없이 내용이 같으면 같은 배치가 되도록 압축을 푼 내용으로 계산한다.
    sha256 = hashlib.sha256(body).hexdigest()
    batch_id = register_batch(conn, "statcast", partition_key, path.as_posix(), sha256, len(rows))
    try:
        with conn.transaction():
            staged = stage_statcast(conn, batch_id, competition, rows)
            set_batch_status(conn, batch_id, "STAGED")
    except Exception:
        set_batch_status(conn, batch_id, "FAILED")
        raise
    log.info("적재: %s, 배치 %d, %d행", partition_key, batch_id, staged)
    return staged


def run_days(conn: psycopg.Connection, client: SavantClient, start: date, end: date) -> list[date]:
    """하루씩 수집하고 적재한다. 하루가 실패해도 나머지는 계속하고, 실패한 날짜를 돌려준다."""
    failed = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        try:
            load_statcast_file(conn, client.download_day(day), f"mlb/{day}", "MLB")
        except Exception:
            log.exception("실패: %s", day)
            failed.append(day)
    return failed


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="pitchbridge")
    run = parser.add_subparsers(dest="command", required=True).add_parser("run", help="수집하고 적재한다")
    run.add_argument("--source", required=True, choices=["statcast", "wbc"])
    run.add_argument("--date", type=date.fromisoformat, help="statcast: 경기 날짜 (YYYY-MM-DD)")
    run.add_argument("--end-date", type=date.fromisoformat, help="statcast: 기간의 마지막 날짜. 없으면 하루만 실행")
    run.add_argument("--pitcher", type=int, help="wbc: 투수 ID")
    args = parser.parse_args(argv)
    if args.source == "statcast":
        if args.date is None or args.pitcher is not None:
            run.error("--source statcast에는 --date와 --end-date만 씁니다.")
        args.end_date = args.end_date or args.date
        if args.end_date < args.date:
            run.error("--end-date가 --date보다 빠릅니다.")
    elif args.pitcher is None or args.date is not None or args.end_date is not None:
        run.error("--source wbc에는 --pitcher만 씁니다.")
    return args


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_env_file()
    client = SavantClient(RAW_DIR)
    with connect() as conn:
        if args.source == "wbc":
            path = client.download_wbc_pitcher(args.pitcher)
            load_statcast_file(conn, path, f"wbc/{args.pitcher}", "WBC")
            return
        failed = run_days(conn, client, args.date, args.end_date)
    if failed:
        raise SystemExit(f"실패한 날짜 {len(failed)}일: {', '.join(map(str, failed))}. 같은 명령을 다시 실행하세요.")


if __name__ == "__main__":
    main()
