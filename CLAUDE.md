# CLAUDE.md

투구 트래킹 데이터(Statcast, TrackMan)를 표준화하고, 품질을 검사하고, KBO ABS 존으로 재판정해 API로 제공하는 4일짜리 프로젝트다. 상세 설계와 일정은 `PROJECT_PLAN.md`에 있다. **작업 전에 해당 장을 먼저 읽는다.**

## 일하는 방식

- 대화와 문서는 한국어, 코드의 이름은 영어로 쓴다.
- `PROJECT_PLAN.md` 10장의 체크박스를 위에서부터 **한 번에 하나씩** 한다. 끝나면 체크하고 다음으로 넘어가기 전에 멈춘다.
- 코드를 쓰기 전에 무엇을 어떻게 만들지 3줄 안으로 말한다.
- 작업이 끝나면 아래 세 가지를 짧게 설명한다. 설계 근거를 바로 검토하고 기록으로 남기기 위해서다.
  1. 무엇을 만들었나
  2. 왜 이 방법을 골랐나 (다른 방법과 비교)
  3. 예상되는 질문 하나와 답
- 계획에 없는 기능, 라이브러리, 테이블은 먼저 묻는다.
- 막히면 우회하지 말고 원인과 선택지를 말한다.

## 환경

- **Python 3.12로 고정한다.** 로컬, Docker, Airflow, CI 모두 같은 버전을 쓴다.
  - `.python-version`: `3.12`
  - `pyproject.toml`: `requires-python = ">=3.12,<3.13"`, ruff `target-version = "py312"`
  - API 이미지: `python:3.12-slim`
  - Airflow 이미지: 태그에 `python3.12`가 붙은 것
- 로컬 환경은 `uv`로 만든다: `uv python install 3.12 && uv sync`
- 3.13 이상에서만 되는 문법과 표준 라이브러리는 쓰지 않는다.
- PostgreSQL은 16을 쓴다.

## 명령

Makefile에 아래 이름으로 만든다. 아직 없는 명령은 해당 작업을 할 때 추가한다.

```bash
make up          # PostgreSQL, API 실행
make test        # pytest
make lint        # ruff check + ruff format --check
make demo        # 2026-09-02 하루치와 WBC 곽빈 적재 후 API 호출
make down
uv run python -m pitchbridge.cli run --source statcast --date 2026-09-02
uv run python -m pitchbridge.cli run --source wbc --pitcher 808971
uv run python -m pitchbridge.cli run --source trackman --file data/raw/trackman/Track_Combo.csv
```

## 데이터 흐름

`raw(csv.gz 파일) → stg(벤더별) → core.fact_pitch(표준) → 품질 검사 → mart(ABS 뷰) → FastAPI`

- 비즈니스 로직은 `src/pitchbridge/`에만 둔다. Airflow DAG는 CLI를 호출만 한다.
- `trajectory.py`와 `standardize.py`는 순수 함수로 둔다. DB나 네트워크에 접근하지 않는다.

## 반드시 지킬 규칙

**단위와 좌표**
- `stg`는 벤더 원본 단위, `core`부터는 cm, km/h, rpm, 도.
- 좌표는 포수 시점, 1루 쪽이 +. TrackMan의 `RelSide`, `HorzBreak`, `PlateLocSide`는 × −1.
- TrackMan의 `x0`, `vx0`, `ax0`는 이미 포수 시점이다. **부호를 바꾸지 않는다.**
- 단위가 있는 컬럼과 변수는 이름에 단위를 붙인다 (`_cm`, `_kmh`, `_ft`).

**측정면**
- 벤더가 준 `plate_x`, `plate_z`를 `core`에 그대로 넣지 않는다. 항상 `trajectory.position_at`으로 계산한다.
- 벤더 값은 품질 검사의 비교 대상으로만 쓴다.
- 측정면(17/12, 8.5/12)과 ABS 비율(0.5575 등)을 코드에 직접 쓰지 않는다. `core.source_spec`, `core.abs_rule`에서 읽는다. 예외는 `trajectory.py`의 세 면 상수뿐이다.

**적재**
- 모든 적재는 다시 실행해도 결과가 같아야 한다. `ON CONFLICT ... DO UPDATE`를 쓴다.
- 품질 검사가 FAIL이면 `core`에 남기지 않는다. 검사 결과는 남긴다.
- 품질 기준을 통과시키려고 임계값을 올리지 않는다. 데이터나 코드의 원인을 먼저 찾는다.

**수집**
- Savant 요청은 하루 단위, 순차 실행, 요청 사이 3초 대기. 이미 받은 원본이 있으면 다시 받지 않는다.
- WBC 주소에는 `wbc=true`가 필요하다. 빠지면 다른 경기 데이터가 오류 없이 내려온다.
- CLI의 `--source wbc`도 DB에는 `source = 'statcast'`, `competition = 'WBC'`로 저장한다.
- WBC와 MLB 포스트시즌은 `game_type` 코드가 같다. `competition`으로 구분한다.

**보안과 저작권**
- `data/`, `.env`, 원본 CSV를 커밋하지 않는다. 테스트에는 필요한 투구 몇 개의 값만 넣는다.
- 비밀번호와 키는 환경 변수로만 읽는다.
- SQL은 파라미터 바인딩만 쓴다.

**숫자**
- README의 수치는 실제로 실행해서 얻은 값만 적는다. 측정하지 않은 값은 `TODO`로 둔다.

## 테스트

- 새 함수마다 테스트를 함께 쓴다. 네트워크가 필요한 테스트는 `@pytest.mark.network`로 나누고 기본 실행에서 뺀다.
- 아래 값과 다르면 구현이 틀린 것이다. 테스트를 고치지 말고 코드를 고친다.

| 확인 항목 | 기대값 |
|---|---|
| `tests/test_trajectory.py` | 12개 통과 |
| Statcast 하루 행 수 | 2025-09-03: 4,489 / 2026-09-02: 4,624 |
| TrackMan | 3,344행, 21경기, 중복 키 0건 |
| 궤적 오차 중앙값 | 약 0.0025ft |
| ABS 2026-09-02 (MLB → KBO) | 2,335구 중 716 → 805 |
| ABS 곽빈 WBC (MLB → KBO) | 40구 중 11 → 13 |

Statcast는 과거 값이 수정될 수 있다. 행 수나 판정 수가 조금 다르면 원본의 변경인지 먼저 확인하고 사용자에게 알린다.

## 하지 않는 것

대시보드, 머신러닝, 스트리밍, 영상 처리, KBO 사이트 크롤링, 쿠버네티스, 파티셔닝
