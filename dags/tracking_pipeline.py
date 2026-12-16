"""MLB 하루치를 수집해 표준 테이블까지 적재한다. 처리 로직은 pitchbridge CLI에 있고, 여기서는 호출만 한다.

예약 실행은 전날 경기를 처리한다. 수동 실행은 date에 날짜를 넣으면 그날을, 비우면 실행한 날의 전날을 처리한다.
"""

from datetime import datetime, timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param

PROJECT_DIR = "/opt/pitchbridge"
CLI = f"{PROJECT_DIR}/.venv/bin/python -m pitchbridge.cli"
GAME_DATE = "{{ params.date or macros.ds_add(dag_run.run_after.strftime('%Y-%m-%d'), -1) }}"


def cli_task(task_id: str, arguments: str, **options) -> BashOperator:
    return BashOperator(task_id=task_id, bash_command=f"{CLI} {arguments}", cwd=PROJECT_DIR, **options)


def step_task(step: str, **options) -> BashOperator:
    return cli_task(step, f"run --source statcast --date '{GAME_DATE}' --step {step}", **options)


with DAG(
    dag_id="tracking_pipeline",
    description="Statcast 하루치: 수집 → stg 적재 → 표준화·검사·공개 → 이름과 구장",
    doc_md=__doc__,
    schedule="0 12 * * *",  # 12:00 UTC. 미국 서부의 야간 경기까지 끝난 뒤다
    start_date=datetime(2026, 9, 1),
    catchup=False,
    max_active_runs=1,  # Savant에는 동시에 요청하지 않는다
    params={"date": Param(None, type=["null", "string"], format="date", description="처리할 경기 날짜 (YYYY-MM-DD)")},
) as dag:
    # 서버 오류는 CLI가 이미 3번 재시도한다. 오래가는 장애에 대비해 30분 뒤 한 번 더 실행한다.
    fetch = step_task("fetch", retries=1, retry_delay=timedelta(minutes=30))
    # 품질 검사 실패는 다시 실행해도 같으므로 재시도하지 않는다.
    stage = step_task("stage")
    # 표준화, 검사, 공개는 한 트랜잭션이다. 나누면 검사하지 않은 데이터가 core에 보인다.
    core = step_task("core")
    enrich = cli_task("enrich", "enrich")

    fetch >> stage >> core >> enrich
