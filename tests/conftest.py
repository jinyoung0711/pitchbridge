from pathlib import Path

import psycopg
import pytest

from pitchbridge.db import connect, load_env_file

TEST_DB = "pitchbridge_test"
ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def test_db():
    """실제 데이터와 섞이지 않게 테스트 전용 DB를 새로 만든다."""
    load_env_file(ROOT / ".env")
    try:
        admin = connect()
    except (psycopg.OperationalError, KeyError) as error:
        pytest.fail(f"PostgreSQL에 연결할 수 없습니다. 먼저 make up을 실행하세요. ({error})", pytrace=False)
    with admin:
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")
        admin.execute(f"CREATE DATABASE {TEST_DB}")
        with connect(TEST_DB) as conn:
            for name in ("schema.sql", "seed.sql"):
                conn.execute((ROOT / "db" / name).read_text(encoding="utf-8"))
        yield TEST_DB
        admin.execute(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)")


@pytest.fixture
def conn(test_db):
    with connect(test_db) as conn:
        conn.execute("TRUNCATE ops.ingest_batch, core.dim_game, core.dim_player RESTART IDENTITY CASCADE")
        yield conn


@pytest.fixture
def raw_dir():
    """이미 받은 원본을 다시 받지 않도록 프로젝트의 보관 폴더를 쓴다."""
    return ROOT / "data" / "raw"
