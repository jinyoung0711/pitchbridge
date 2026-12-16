"""PostgreSQL 연결. 접속 정보는 환경 변수로만 읽는다."""

import os
from pathlib import Path

import psycopg


def load_env_file(path: Path = Path(".env")) -> None:
    """로컬 실행용. 이미 설정된 환경 변수는 덮어쓰지 않는다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        name, separator, value = line.strip().partition("=")
        if separator and not name.startswith("#"):
            os.environ.setdefault(name, value)


def connect(dbname: str | None = None) -> psycopg.Connection:
    """autocommit으로 연결한다. 묶어야 하는 작업은 conn.transaction()으로 범위를 정한다."""
    return psycopg.connect(
        host=os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        port=os.environ.get("POSTGRES_PORT", "5432"),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=dbname or os.environ["POSTGRES_DB"],
        autocommit=True,
        connect_timeout=10,
    )
