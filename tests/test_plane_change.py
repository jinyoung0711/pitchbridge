"""기준 변경 감지 시연.

Statcast는 2026년에 공 위치를 재는 면을 앞면에서 중간면으로 바꿨다.
우리가 이 사실을 모르고 core.source_spec을 그대로 뒀다면 첫 배치에서 잡혀야 한다.
"""

import pytest
from conftest import ROOT
from test_load_core import facts, statcast_pitch
from test_quality import DAY, load_file

from pitchbridge.quality import QualityError

PITCHES = [
    statcast_pitch("statcast 2026 FF", str(DAY), pitch_number="1"),
    statcast_pitch("statcast 2026 CH", str(DAY), pitch_number="2", pitch_type="CH"),
]


def restore_spec(conn):
    conn.execute((ROOT / "db" / "seed.sql").read_text(encoding="utf-8"))


@pytest.fixture
def outdated_spec(conn):
    """2026년 기준이 없고 2025년 기준(앞면)이 계속되는 상태로 만든다."""
    conn.execute("DELETE FROM core.source_spec WHERE source = 'statcast' AND valid_from = '2026-01-01'")
    conn.execute("UPDATE core.source_spec SET valid_to = 'infinity' WHERE source = 'statcast'")
    yield
    restore_spec(conn)


def trajectory_history(conn):
    return conn.execute(
        "SELECT status, metric_value FROM ops.dq_result WHERE check_name = 'trajectory_median' ORDER BY result_id"
    ).fetchall()


def test_plane_change_is_detected_and_recovers_after_fixing_spec(conn, tmp_path, outdated_spec):
    with pytest.raises(QualityError, match="trajectory_median"):
        load_file(conn, tmp_path, PITCHES)

    assert facts(conn) == []
    assert conn.execute("SELECT status FROM ops.ingest_batch").fetchall() == [("FAILED",)]
    ((status, wrong_plane_cm),) = trajectory_history(conn)
    assert status == "FAIL"

    # 코드를 고치지 않고 기준만 바로잡은 뒤 같은 파일을 다시 적재한다.
    restore_spec(conn)
    assert load_file(conn, tmp_path, PITCHES) == 2

    assert len(facts(conn)) == 2
    assert conn.execute("SELECT status FROM ops.ingest_batch").fetchall() == [("LOADED",)]
    _, (status, right_plane_cm) = trajectory_history(conn)
    assert status == "PASS"
    assert wrong_plane_cm > 10 * right_plane_cm
