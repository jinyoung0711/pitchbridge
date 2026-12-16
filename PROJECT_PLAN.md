# PROJECT_PLAN — PitchBridge (가칭)

> 벤더마다 기준이 다른 투구 트래킹 데이터를 하나의 규격으로 표준화하고, 품질을 자동 검사하고, KBO ABS 존으로 다시 판정해 API로 제공한다.

| 항목 | 내용 |
|---|---|
| 개발 기간 | 2026-12-17(목) ~ 12-20(일), 4일 |
| 핵심 질문 | "해외 투수의 공을 KBO ABS 존으로 판정하면 스트라이크가 얼마나 늘거나 줄까?" |
| 스택 | Python 3.12, PostgreSQL 16, FastAPI, Airflow, Docker Compose, AWS EC2 |
| 규모 | 약 24만 구 (MLB 2025년 9월 + 2026년 9월, 추정치) + WBC + TrackMan 3,344구 |

**끝났다고 말할 수 있는 기준**

1. `make up && make demo` 두 명령으로 새 컴퓨터에서 하루치 데이터가 적재되고 API가 응답한다.
2. 같은 날짜를 두 번 적재해도 행 수와 값이 변하지 않는다.
3. Statcast의 2026년 측정 기준 변경을 품질 검사가 자동으로 잡아낸다.
4. 투수 한 명의 ABS 재판정 결과를 API로 조회할 수 있다.

---

## 1. 풀려는 문제

두 벤더의 데이터를 그대로 합치면 값이 틀린다.

| 차이 | Statcast | TrackMan V3 | 그대로 합치면 |
|---|---|---|---|
| 공 위치를 재는 면 | 2025년까지 앞면, **2026년부터 중간면** | 앞면 | 높이가 중앙값 약 2.4cm 어긋남 |
| 좌우 부호 | 포수 시점, 1루 쪽이 + | **반대 부호** (데이터로 확인) | 몸쪽과 바깥쪽이 뒤집힘 |
| 무브먼트 단위 | 피트 | 인치 | 12배 차이 |
| 구종 이름 | `FF` | `Four-Seam`(자동), `Fastball`(수동) | 같은 구종이 나뉨 |
| 투구 식별자 | 경기 ID + 타석 + 투구 번호 | 공개 파일에 경기 ID 없음 | 중복 키 408개 |

2026-07-08 MLB 15경기에서 타자가 치지 않은 2,289구를 확인했더니, 측정면을 잘못 쓰면 75구(3.3%)의 볼·스트라이크 판정이 바뀌었다.

---

## 2. 데이터

### 2.1 받는 방법

**A. Statcast MLB 정규시즌** — 하루씩 요청한다. 하루 약 4,400~4,600행, 3MB, 응답 약 11초.

```text
https://baseballsavant.mlb.com/statcast_search/csv?all=true&type=details&player_type=pitcher&hfGT=R%7C&game_date_gt=2026-09-02&game_date_lt=2026-09-02
```

**B. Statcast WBC 2026** — 투수 ID로 요청한다.

```text
https://baseballsavant.mlb.com/statcast-search-world-baseball-classic/csv?hfGT=F%7CD%7CL%7CW%7C&hfSea=2026%7C&player_type=pitcher&pitchers_lookup%5B%5D=808971&group_by=name&min_pitches=0&min_results=0&min_pas=0&sort_col=pitches&sort_order=desc&type=details&all=true&minors=false&wbc=true
```

- `wbc=true`를 빼면 **오류 없이 다른 경기 데이터**가 내려온다. 받은 뒤 `game_date`가 2026년 3월인지 반드시 확인한다.
- `hfTeam=KOR%7C` 필터는 0건이었다. 선수 ID로 받는다.
- `pybaseball` 2.2.7은 WBC를 지원하지 않는다. 수집 클라이언트를 직접 만든다.

| 투수 | ID | 투구 수 | | 투수 | ID |
|---|---|---|---|---|---|
| 곽빈 | 808971 | 69 | | 고영표 | 808978 |
| 김택연 | 823559 | 32 | | 소형준 | 808984 |
| 류현진 | 547943 | | | 손주영 | 838333 |
| 박영현 | 823561 | | | 조병현 | 823568 |
| 고우석 | 808970 | | | 노경은 | 628359 |
| 데인 더닝 | 641540 | | | 정우주 | 838331 |
| 유영찬 | 823590 | | | 김영규 | 838342 |

**C. TrackMan V3 대학 연습경기** — [Mendeley Data](https://data.mendeley.com/datasets/xfnz6mkdzm/3)에서 `Track_Combo.csv`를 받는다. `.txt`는 UTF-16이라 쓰지 않는다. 21경기 3,344구, 141개 컬럼.

**D. 경기·선수 정보 (MLB Stats API)**

```text
https://statsapi.mlb.com/api/v1/people?personIds=808971,823559
https://statsapi.mlb.com/api/v1/schedule?sportId=51&date=2026-03-08    (WBC)
https://statsapi.mlb.com/api/v1/schedule?sportId=1&date=2026-09-02     (MLB)
```

`gamePk`와 선수 `id`가 Statcast의 `game_pk`, `pitcher`, `batter`와 이어진다. 구장 이름은 `venue.name`에 있다.

### 2.2 미리 확인한 사실

궤적을 다시 계산해 벤더가 준 공 높이와 비교한 값이다. 단위는 피트, 절대 오차의 중앙값.

| 데이터 | 행 수 | 앞면 기준 | 중간면 기준 | 결론 |
|---|---:|---:|---:|---|
| MLB 2025-09-03 | 4,489 | **0.0026** | 0.0795 | 앞면 |
| MLB 2026-07-08 | 4,442 | 0.0781 | **0.0025** | 중간면 |
| MLB 2026-09-02 | 4,624 | 0.0781 | **0.0025** | 중간면 |
| WBC 2026 (곽빈, 김택연) | 101 | 0.0738 | **0.0025** | 중간면 |
| TrackMan V3 | 3,344 | **0.0022** | 0.0838 | 앞면 |

함정으로 알려 둘 것:

- **트래킹 값이 없는 Statcast 행은 정상일 수 있다.** 확인한 사흘의 결측 48건은 모두 `automatic_ball`, `automatic_strike`(공을 던지지 않은 자동 판정)였다.
- **WBC의 `game_type`은 MLB 포스트시즌과 같은 코드(F, D, L, W)를 쓴다.** `competition` 컬럼을 따로 둔다.
- **WBC에는 존 값이 서로 맞지 않는 행이 있다.** 곽빈 투구 중 2건은 `sz_top`과 `sz_bot`으로 구한 타자 키가 약 12cm 다르다. 이런 행은 ABS 재판정에서 뺀다.
- **TrackMan `Date`는 익명화된 날짜**이고, 하루에 두 경기가 있는 날이 있다. 파일 순서대로 읽으면서 `PitchNo`가 줄어드는 지점마다 경기를 나누면 정확히 21경기, 중복 0건이 된다.
- **TrackMan의 `Undefined`**: `PitcherThrows` 95건, `BatterSide` 67건. NULL로 바꾼다.

### 2.3 이용 조건

- MLB 데이터는 개인적, 비상업적, 비대량 이용만 허용된다([고지문](http://gdx.mlb.com/components/copyright.txt)). 수집 범위를 두 달로 제한하고, 요청 사이에 3초를 쉬고, **원본을 저장소에 올리지 않는다.**
- TrackMan 데이터는 CC BY 4.0이다. README에 출처를 적는다.

---

## 3. 구조

```mermaid
flowchart LR
  A[Statcast CSV] --> R[raw<br/>원본 csv.gz]
  B[TrackMan CSV] --> R
  R --> S[stg<br/>벤더별 테이블]
  S --> C[core<br/>표준 투구 테이블]
  C --> Q{품질 검사}
  Q -->|통과| M[mart<br/>ABS 재판정 뷰]
  Q -->|실패| F[배치 중단, 결과 기록]
  M --> P[FastAPI]
```

```text
pitchbridge/
├─ README.md  PROJECT_PLAN.md  CLAUDE.md
├─ Makefile  docker-compose.yml  pyproject.toml  .python-version  .env.example
├─ db/            schema.sql  seed.sql
├─ dags/          tracking_pipeline.py
├─ src/pitchbridge/
│  ├─ cli.py            python -m pitchbridge.cli run --source statcast --date 2026-09-02
│  ├─ extract/          savant.py  trackman.py  statsapi.py
│  ├─ trajectory.py     궤적 재계산 (5장)
│  ├─ standardize.py    벤더별 값 → 표준 규격 (4장)
│  ├─ load.py           적재, upsert
│  ├─ quality.py        품질 검사 (7장)
│  └─ api/              main.py  queries.py
├─ tests/
├─ docs/          column_mapping.md  vendor_inquiry_en.md
└─ data/          .gitignore 대상
```

**설계 결정**

| 결정 | 이유 |
|---|---|
| 원본은 파일로 보관하고 DB에는 필요한 컬럼만 적재 | 변환 로직이 바뀌어도 다시 받지 않고 재처리할 수 있다 |
| 모든 기능을 CLI로 먼저 만들고 Airflow는 CLI를 호출만 함 | 시간이 모자라면 Airflow만 빼도 파이프라인이 동작한다 |
| 측정면과 ABS 규정을 코드가 아닌 테이블로 관리 | 규정이나 벤더 기준이 바뀌면 행 하나만 추가한다 |
| 세 면(앞, 중간, 끝)의 공 위치를 미리 계산해 저장 | ABS 규정이 바뀌어도 투구를 다시 계산하지 않고 SQL로 판정한다 |
| Python 3.12로 고정 | 현재 가장 많이 쓰이는 버전이고, Airflow, pandas, FastAPI, psycopg가 모두 지원한다 |
| 파티셔닝은 하지 않음 | 24만 행에는 인덱스로 충분하다. 실행 계획으로 확인한 뒤 기록한다 |

---

## 4. 표준 규격

- **단위:** 거리 cm, 속도 km/h, 각도 도, 회전수 rpm
- **좌표:** 원점은 홈플레이트 뒤쪽 꼭짓점의 지면. **포수 시점에서 오른쪽(1루 쪽)이 +**, 위쪽이 +
- **결측:** 빈 문자열과 `Undefined`는 NULL

### 4.1 컬럼 매핑

| 표준 컬럼 | Statcast | TrackMan V3 | 변환 |
|---|---|---|---|
| `source_pitch_key` | `game_pk-at_bat_number-pitch_number` | `game_seq-PitchNo` | 문자열 결합 |
| `release_speed_kmh` | `release_speed` (mph) | `RelSpeed` (mph) | × 1.609344 |
| `spin_rate_rpm` | `release_spin_rate` | `SpinRate` | 그대로 |
| `spin_axis_deg` | `spin_axis` | `SpinAxis` | 그대로 |
| `release_side_cm` | `release_pos_x` (ft) | `RelSide` (ft) | × 30.48, TrackMan은 **× −1** |
| `release_height_cm` | `release_pos_z` (ft) | `RelHeight` (ft) | × 30.48 |
| `extension_cm` | `release_extension` (ft) | `Extension` (ft) | × 30.48 |
| `move_side_cm` | `pfx_x` (ft) | `HorzBreak` (in) | Statcast × 30.48, TrackMan × 2.54 **× −1** |
| `move_vert_cm` | `pfx_z` (ft) | `InducedVertBreak` (in) | Statcast × 30.48, TrackMan × 2.54 |
| `plate_*_cm` | 재계산 (5장) | 재계산 (5장) | 앞면, 중간면, 끝면 |

부호는 우완 포심의 중앙값으로 확인했다. 무브먼트 좌우 값이 Statcast −6.96인치, TrackMan +7.26인치로 크기는 비슷하고 부호가 반대다.

> **주의:** 무브먼트는 두 벤더 모두 단순 궤적 재계산과 중앙값 0.7~1.2인치 차이가 난다. 벤더 내부 계산 방식이 다르기 때문으로 보인다. 무브먼트는 재계산 검사 대상에서 빼고, 벤더가 준 값의 단위와 부호만 바꾼다.

### 4.2 구종

| 표준 | Statcast | TrackMan `AutoPitchType` |
|---|---|---|
| FF 포심 | FF | Four-Seam |
| SI 싱커 | SI | Sinker |
| FC 커터 | FC | Cutter |
| SL 슬라이더 | SL | Slider |
| ST 스위퍼 | ST | (구분 없음) |
| SV 슬러브 | SV | (구분 없음) |
| CU 커브 | CU, KC, CS | Curveball |
| CH 체인지업 | CH | Changeup |
| FS 스플리터 | FS, FO | Splitter |
| KN 너클볼 | KN | |
| OTHER | FA, EP, SC, PO | Other |
| UNKNOWN | 빈 값 | 빈 값 |

TrackMan은 스위퍼를 나누지 않으므로 벤더끼리 비교할 때는 SL, ST, SV를 하나로 묶는다. 수동 태그(`TaggedPitchType`)는 표기가 다르고(`ChangeUp`) 포심과 싱커를 대부분 `Fastball`로 적으므로 쓰지 않는다.

### 4.3 투구 결과

| 표준 | Statcast `description` | TrackMan `PitchCall` |
|---|---|---|
| BALL | ball, blocked_ball | BallCalled, BallinDirt |
| CALLED_STRIKE | called_strike | StrikeCalled |
| SWINGING_STRIKE | swinging_strike, swinging_strike_blocked, missed_bunt, foul_tip | StrikeSwinging |
| FOUL | foul, foul_bunt | FoulBall |
| IN_PLAY | hit_into_play | InPlay |
| HBP | hit_by_pitch | HitByPitch |
| NO_PITCH | automatic_ball, automatic_strike | |
| OTHER | 그 밖의 값 (경고 기록) | BallIntentional 등 |

ABS 재판정은 BALL과 CALLED_STRIKE만 대상으로 한다.

---

## 5. 궤적 재계산

투구는 등가속도 운동으로 근사한다. 벤더가 주는 속도와 가속도는 홈플레이트에서 50피트 떨어진 지점의 값이다.

1. `y(t) = 50 + vy·t + ½·ay·t²`에서 공이 목표 면에 닿는 시간 `t`를 구한다.
2. 그 `t`를 좌우와 높이 식에 넣어 위치를 구한다.

Statcast는 50피트 지점의 위치를 주지 않으므로, 릴리스 위치에서 시작해 같은 식으로 계산한다. 목표 면의 y값은 앞면 17/12, 중간면 8.5/12, 끝면 0피트다.

```python
# src/pitchbridge/trajectory.py
"""투구 궤적 재계산. 입력과 출력 단위는 피트와 초, 좌표는 포수 시점(1루 쪽 +)."""
import numpy as np

Y_REF = 50.0  # 속도와 가속도가 정의된 지점
Y_FRONT = 17 / 12  # 홈플레이트 앞면
Y_MID = 8.5 / 12  # 중간면
Y_BACK = 0.0  # 끝면(뒤쪽 꼭짓점)


def time_at(y, vy, ay):
    """공이 y 지점에 있는 시각. 기준 지점(50ft)을 0초로 둔다."""
    vy, ay = np.asarray(vy, float), np.asarray(ay, float)
    return (-vy - np.sqrt(vy**2 - 2 * ay * (Y_REF - np.asarray(y, float)))) / ay


def position_at(y_target, x0, y0, z0, vx, vy, vz, ax, ay, az):
    """(x0, y0, z0)를 지나는 공이 y_target 면을 지날 때의 (x, z).

    Statcast: (release_pos_x, release_pos_y, release_pos_z)
    TrackMan: (x0, y0, z0). RelSide가 아니라 x0를 쓴다. x0는 이미 포수 시점이다.
    """
    t0, t1 = time_at(y0, vy, ay), time_at(y_target, vy, ay)

    def move(p, v, a):
        return np.asarray(p, float) + np.asarray(v, float) * (t1 - t0) + 0.5 * np.asarray(a, float) * (t1**2 - t0**2)

    return move(x0, vx, ax), move(z0, vz, az)
```

```python
# tests/test_trajectory.py
"""실제 투구로 확인한 기준값. 벤더가 준 공 위치를 0.02ft 안에서 재현해야 한다."""
import pytest

from pitchbridge.trajectory import Y_FRONT, Y_MID, position_at

TOL = 0.02
CASES = [
    # (설명, 측정면, 시작 위치 x y z, 속도, 가속도, 벤더가 준 x z)
    ("statcast 2025 ST", Y_FRONT, (-2.81, 54.28, 5.7), (2.836595, -118.811715, 0.536587), (12.782537, 25.088601, -30.250426), (-0.328869, 3.193436)),
    ("statcast 2025 FF", Y_FRONT, (-2.78, 53.93, 5.47), (8.011324, -134.722819, -0.207955), (-10.632955, 29.143802, -18.503521), (-0.281653, 4.088155)),
    ("statcast 2026 FF", Y_MID, (-1.6, 54.35, 5.87), (1.352754, -141.023681, -6.157238), (-11.244287, 34.486048, -9.650717), (-1.808249, 2.786405)),
    ("statcast 2026 CH", Y_MID, (-1.56, 54.16, 5.88), (2.115379, -125.673167, -7.340324), (-16.293158, 26.780643, -22.39559), (-1.982435, 0.757487)),
    # TrackMan의 PlateLocSide는 부호를 뒤집어 비교한다.
    ("trackman SL", Y_FRONT, (-0.55949, 50, 5.28124), (1.54684, -116.03454, -1.11552), (6.86087, 24.21574, -33.80643), (0.77511, 1.54649)),
    ("trackman SI", Y_FRONT, (-0.55916, 50, 5.09818), (2.16222, -130.96974, -4.87824), (-16.57056, 30.65711, -20.94158), (-0.95868, 1.6228)),
]


@pytest.mark.parametrize("name,plane,p,v,a,expected", CASES, ids=[c[0] for c in CASES])
def test_reproduces_vendor_location(name, plane, p, v, a, expected):
    x, z = position_at(plane, *p, *v, *a)
    assert x == pytest.approx(expected[0], abs=TOL)
    assert z == pytest.approx(expected[1], abs=TOL)


@pytest.mark.parametrize("name,plane,p,v,a,expected", CASES, ids=[c[0] for c in CASES])
def test_wrong_plane_is_detected(name, plane, p, v, a, expected):
    wrong = Y_MID if plane == Y_FRONT else Y_FRONT
    _, z = position_at(wrong, *p, *v, *a)
    assert abs(z - expected[1]) > TOL
```

---

## 6. 테이블 설계

```sql
-- db/schema.sql (PostgreSQL 16)
CREATE SCHEMA IF NOT EXISTS ops;
CREATE SCHEMA IF NOT EXISTS stg;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS mart;

-- 수집 이력. 같은 파일을 다시 받으면 sha256이 같아 새 배치가 생기지 않는다.
CREATE TABLE ops.ingest_batch (
    batch_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source        text NOT NULL CHECK (source IN ('statcast', 'trackman')),
    partition_key text NOT NULL,              -- 'mlb/2026-09-02', 'wbc/808971', 'track_combo_v3'
    raw_path      text NOT NULL,
    sha256        char(64) NOT NULL,
    row_count     integer NOT NULL CHECK (row_count >= 0),
    status        text NOT NULL DEFAULT 'FETCHED'
                  CHECK (status IN ('FETCHED', 'STAGED', 'LOADED', 'FAILED')),
    fetched_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, partition_key, sha256)
);

CREATE TABLE ops.dq_result (
    result_id    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id     bigint NOT NULL REFERENCES ops.ingest_batch,
    check_name   text NOT NULL,
    status       text NOT NULL CHECK (status IN ('PASS', 'WARN', 'FAIL')),
    metric_value double precision,
    threshold    double precision,
    details      jsonb NOT NULL DEFAULT '{}',
    checked_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON ops.dq_result (batch_id, status);

-- 벤더별 테이블. 단위와 이름은 원본 그대로 둔다.
CREATE TABLE stg.statcast_pitch (
    game_pk integer, at_bat_number smallint, pitch_number smallint,
    batch_id bigint NOT NULL REFERENCES ops.ingest_batch,
    competition text NOT NULL CHECK (competition IN ('MLB', 'WBC')),
    game_date date NOT NULL, game_type text, home_team text, away_team text,
    pitcher integer NOT NULL, batter integer NOT NULL, player_name text,
    p_throws text, stand text, inning smallint, inning_topbot text,
    balls smallint, strikes smallint, outs_when_up smallint,
    pitch_type text, description text, events text,
    release_speed real, release_spin_rate real, spin_axis real,
    release_pos_x double precision, release_pos_y double precision, release_pos_z double precision,
    release_extension real, pfx_x real, pfx_z real,
    vx0 double precision, vy0 double precision, vz0 double precision,
    ax double precision, ay double precision, az double precision,
    plate_x double precision, plate_z double precision, sz_top real, sz_bot real,
    PRIMARY KEY (game_pk, at_bat_number, pitch_number)
);

CREATE TABLE stg.trackman_pitch (
    game_seq smallint, pitch_no smallint,     -- game_seq: PitchNo가 줄어드는 지점마다 +1
    batch_id bigint NOT NULL REFERENCES ops.ingest_batch,
    anonymized_date date, pitcher_id text, batter_id text, pitcher_team text, batter_team text,
    pitcher_throws text, batter_side text, inning smallint, top_bottom text,
    balls smallint, strikes smallint, outs smallint,
    tagged_pitch_type text, auto_pitch_type text, pitch_call text,
    rel_speed real, spin_rate real, spin_axis real,
    rel_height real, rel_side real, extension real, induced_vert_break real, horz_break real,
    x0 double precision, y0 double precision, z0 double precision,
    vx0 double precision, vy0 double precision, vz0 double precision,
    ax0 double precision, ay0 double precision, az0 double precision,
    plate_loc_height double precision, plate_loc_side double precision,
    pitch_location_confidence text,
    PRIMARY KEY (game_seq, pitch_no)
);

-- 벤더 측정 기준. 기준이 바뀌면 행을 추가한다.
CREATE TABLE core.source_spec (
    source text NOT NULL,
    valid_from date NOT NULL,
    valid_to date NOT NULL DEFAULT 'infinity',  -- 이 날짜는 포함하지 않는다
    plate_plane_y_ft double precision NOT NULL,
    side_sign smallint NOT NULL CHECK (side_sign IN (-1, 1)),
    note text,
    PRIMARY KEY (source, valid_from),
    CHECK (valid_from < valid_to)
);

CREATE TABLE core.pitch_type_map (
    source text, raw_code text, std_code text NOT NULL,
    PRIMARY KEY (source, raw_code)
);

CREATE TABLE core.dim_player (
    player_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL, source_player_id text NOT NULL,
    full_name text, throws text, bats text,
    UNIQUE (source, source_player_id)
);

CREATE TABLE core.dim_game (
    game_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL, source_game_id text NOT NULL,
    competition text NOT NULL,                -- MLB, WBC, COLLEGE
    game_date date,                           -- TrackMan 공개 데이터는 익명화된 날짜라 NULL
    home_team text, away_team text, venue_name text,
    UNIQUE (source, source_game_id)
);

CREATE TABLE core.fact_pitch (
    pitch_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source text NOT NULL, source_pitch_key text NOT NULL,
    batch_id bigint NOT NULL REFERENCES ops.ingest_batch,
    game_id bigint NOT NULL REFERENCES core.dim_game,
    pitcher_id bigint NOT NULL REFERENCES core.dim_player,
    batter_id bigint NOT NULL REFERENCES core.dim_player,
    inning smallint, balls smallint, strikes smallint, outs smallint,
    pitch_type text NOT NULL DEFAULT 'UNKNOWN', pitch_call text NOT NULL,
    release_speed_kmh real, spin_rate_rpm real, spin_axis_deg real,
    release_side_cm real, release_height_cm real, extension_cm real,
    move_side_cm real, move_vert_cm real,
    plate_x_front_cm real, plate_z_front_cm real,
    plate_x_mid_cm real, plate_z_mid_cm real, plate_z_back_cm real,
    plate_residual_cm real,                   -- 재계산한 높이와 벤더 값의 차이(절댓값)
    batter_height_cm real,                    -- 구할 수 없으면 NULL, ABS 재판정에서 빠진다
    loaded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (source, source_pitch_key)
);
CREATE INDEX fact_pitch_pitcher_idx ON core.fact_pitch (pitcher_id, game_id);
CREATE INDEX fact_pitch_game_idx ON core.fact_pitch (game_id);

-- ABS 규정. 규정이 바뀌면 행을 추가한다.
CREATE TABLE core.abs_rule (
    rule_id text PRIMARY KEY,
    top_pct double precision NOT NULL, bottom_pct double precision NOT NULL,
    width_cm double precision NOT NULL,
    check_back_plane boolean NOT NULL,        -- 끝면에서도 높이를 확인하는가
    back_drop_cm double precision NOT NULL DEFAULT 0,  -- 끝면 존을 얼마나 낮추는가
    ball_edge_counts boolean NOT NULL,        -- 공이 일부만 걸쳐도 스트라이크인가
    note text,
    CHECK (top_pct > bottom_pct)
);

-- 투구 × 규정별 판정. 공 반지름 3.683cm(지름 2.9인치).
CREATE VIEW mart.v_abs_judgement AS
SELECT f.pitch_id, f.game_id, f.pitcher_id, f.pitch_type, f.pitch_call, r.rule_id,
       (abs(f.plate_x_mid_cm) <= r.width_cm / 2 + e.margin
        AND f.plate_z_mid_cm BETWEEN f.batter_height_cm * r.bottom_pct - e.margin
                                 AND f.batter_height_cm * r.top_pct + e.margin
        AND (NOT r.check_back_plane
             OR f.plate_z_back_cm BETWEEN f.batter_height_cm * r.bottom_pct - r.back_drop_cm - e.margin
                                      AND f.batter_height_cm * r.top_pct - r.back_drop_cm + e.margin)
       ) AS is_strike
FROM core.fact_pitch f
CROSS JOIN core.abs_rule r
CROSS JOIN LATERAL (SELECT CASE WHEN r.ball_edge_counts THEN 3.683 ELSE 0 END AS margin) e
WHERE f.pitch_call IN ('BALL', 'CALLED_STRIKE')
  AND f.batter_height_cm IS NOT NULL
  AND f.plate_x_mid_cm IS NOT NULL;
```

```sql
-- db/seed.sql
INSERT INTO core.source_spec (source, valid_from, valid_to, plate_plane_y_ft, side_sign, note) VALUES
  ('statcast', '2015-01-01', '2026-01-01', 17 / 12.0, 1, '홈플레이트 앞면'),
  ('statcast', '2026-01-01', 'infinity', 8.5 / 12.0, 1, '2026년부터 중간면으로 변경'),
  ('trackman', '2015-01-01', 'infinity', 17 / 12.0, -1, '앞면, PlateLocSide 부호 반대');

INSERT INTO core.abs_rule
  (rule_id, top_pct, bottom_pct, width_cm, check_back_plane, back_drop_cm, ball_edge_counts, note) VALUES
  ('mlb_2026', 0.5350, 0.2700, 43.18, false, 0, true, 'MLB ABS 챌린지 존'),
  ('kbo_2024', 0.5635, 0.2764, 47.18, true, 1.5, true, 'KBO ABS 도입 첫해'),
  ('kbo_2026', 0.5575, 0.2704, 47.18, true, 1.5, true, '2025년에 0.6%p 하향, 2026년 유지');

INSERT INTO core.pitch_type_map (source, raw_code, std_code) VALUES
  ('statcast', 'FF', 'FF'), ('statcast', 'SI', 'SI'), ('statcast', 'FC', 'FC'),
  ('statcast', 'SL', 'SL'), ('statcast', 'ST', 'ST'), ('statcast', 'SV', 'SV'),
  ('statcast', 'CU', 'CU'), ('statcast', 'KC', 'CU'), ('statcast', 'CS', 'CU'),
  ('statcast', 'CH', 'CH'), ('statcast', 'FS', 'FS'), ('statcast', 'FO', 'FS'),
  ('statcast', 'KN', 'KN'), ('statcast', 'FA', 'OTHER'), ('statcast', 'EP', 'OTHER'),
  ('statcast', 'SC', 'OTHER'), ('statcast', 'PO', 'OTHER'),
  ('trackman', 'Four-Seam', 'FF'), ('trackman', 'Sinker', 'SI'), ('trackman', 'Cutter', 'FC'),
  ('trackman', 'Slider', 'SL'), ('trackman', 'Curveball', 'CU'), ('trackman', 'Changeup', 'CH'),
  ('trackman', 'Splitter', 'FS'), ('trackman', 'Other', 'OTHER');
```

**적재 규칙**

- `stg`와 `core`는 모두 `INSERT ... ON CONFLICT (...) DO UPDATE`로 적재한다. Statcast는 과거 값도 나중에 수정되므로 무시(`DO NOTHING`)하면 안 된다.
- 하루치를 한 트랜잭션으로 묶는다. 품질 검사가 FAIL이면 롤백하고, 검사 결과와 배치 상태는 별도 트랜잭션으로 남긴다.

---

## 7. 품질 검사

| 검사 | 기준 | 실패 시 |
|---|---|---|
| 행 수 | 원본 CSV 행 수 = 적재 행 수 | FAIL |
| 중복 키 | 0건 | FAIL |
| 날짜 | 모든 `game_date`가 요청한 날짜나 대회 기간 안 | FAIL |
| **궤적 재계산** | 배치의 높이 오차 중앙값 ≤ 0.02ft (0.61cm) | FAIL |
| 개별 오차 | 투구 한 건의 오차 ≤ 0.05ft (1.52cm) | WARN |
| 트래킹 결측 | NO_PITCH를 뺀 결측률 ≤ 1% | WARN |
| 구종 매핑 | 매핑 안 된 코드 0건 | WARN, `UNKNOWN`으로 적재 |
| 타자 키 | `sz_top/0.535`와 `sz_bot/0.27`의 차이 ≤ 0.01ft | WARN, 키를 NULL로 |
| 구속 범위 | 40~110mph | WARN |

**궤적 재계산 검사가 이 프로젝트의 핵심이다.** 측정면이 맞으면 오차 중앙값이 약 0.0025ft, 틀리면 약 0.08ft로 30배 차이가 난다. 벤더가 기준을 말없이 바꿔도 첫 배치에서 잡힌다.

시연 방법: `core.source_spec`에서 2026년 행을 지우고 2025년 행의 `valid_to`를 `infinity`로 바꾼 뒤 2026-09-02를 적재하면 FAIL이 나야 한다. 이 시나리오를 테스트 코드로도 남긴다.

---

## 8. KBO ABS 재판정

| 항목 | KBO 2026 | MLB 2026 |
|---|---|---|
| 상단 | 키의 55.75% | 키의 53.5% |
| 하단 | 키의 27.04% | 키의 27% |
| 좌우 | 47.18cm (플레이트 + 양쪽 2cm) | 43.18cm |
| 확인하는 면 | 중간면과 끝면 모두 | 중간면 |
| 끝면 높이 | 중간면보다 1.5cm 낮게 | 해당 없음 |
| 공이 걸친 경우 | 일부만 들어와도 스트라이크 | 일부만 걸쳐도 스트라이크 |

근거: [KBO 2026 규정](https://www.koreabaseball.com/Kbo/League/GameManage2026.aspx), [끝면 1.5cm (노컷뉴스, 2024)](https://www.nocutnews.co.kr/news/6136307), [공 일부 기준 (서울신문, 2024)](https://m.seoul.co.kr/news/2024/03/07/20240307500149), [2025년 조정 (스포츠경향)](https://sports.khan.co.kr/article/202412041831003)

**타자 키:** 2026년 Statcast의 존 값은 키로 정해지므로 `sz_top / 0.535`로 역산한다. 2025년까지는 사람이 존을 정했기 때문에 역산할 수 없다. **ABS 재판정은 2026년 데이터만 쓴다.**

**맞는지 확인할 기준값** (구현 뒤 같은 값이 나와야 한다)

| 데이터 | 치지 않은 공 | MLB 존 | KBO 존 | 볼→스트라이크 | 스트라이크→볼 |
|---|---:|---:|---:|---:|---:|
| MLB 2026-07-08 | 2,289 | 706 | 786 | 91 | 11 |
| MLB 2026-09-02 | 2,335 | 716 | 805 | 101 | 12 |
| 곽빈 WBC 2026 | 40 | 11 | 13 | 2 | 0 |

곽빈은 치지 않은 공이 42구지만, 존 값이 맞지 않는 2구는 뺐다.

**한계로 적어 둘 것**

- MLB 상단·하단 비율은 2026년 존 값 두 개(`sz_top`, `sz_bot`)가 같은 키로 역산되는 것으로 확인했다.
- 끝면을 홈플레이트 뒤쪽 꼭짓점(y=0)으로 가정했다. 1.5cm와 공 일부 기준은 2024년 보도가 근거다.
- 공 일부 기준이 아니라 공 중심 기준으로 바꾸면 2026-07-08의 KBO 스트라이크가 786개에서 601개로 준다. 이 가정이 결과를 좌우한다.
- 타자 키는 MLB 측정값이고, KBO가 잰 값과 다를 수 있다.

---

## 9. API

| 메서드와 경로 | 설명 |
|---|---|
| `GET /health` | DB 연결 확인 |
| `GET /pitchers/{player_id}/summary` | 구종별 투구 수, 평균 구속, 회전수, 무브먼트 |
| `GET /games/{game_id}/pitches?limit=&cursor=` | 경기의 투구 목록. `pitch_id` 기준 커서 방식 |
| `GET /pitchers/{player_id}/abs?base=mlb_2026&target=kbo_2026` | 두 규정의 판정 비교 |
| `GET /quality/results?status=FAIL&limit=` | 품질 검사 결과 |

- 없는 선수는 404, 잘못된 규정 ID는 422를 돌려준다.
- 응답에는 판정 대상 투구 수(`n`)를 항상 넣는다. 표본이 작으면 비율만 보고 오해하기 쉽다.
- SQL은 파라미터 바인딩만 쓴다.

---

## 10. 일정

### 1일차 12/17(목) — 수집과 원본 보관
- [x] 저장소, `LICENSE`, `.gitignore`(`data/`, `.env`), Docker Compose(PostgreSQL), `schema.sql`, `seed.sql`
- [x] Python 3.12 고정(`.python-version`, `pyproject.toml`, Docker 이미지), `uv`로 로컬 환경 구성
- [x] `trajectory.py`와 테스트 12개 통과 (**가장 먼저**)
- [ ] Savant 수집 클라이언트: 하루 단위 요청, 재시도 3회, 요청 간 3초 대기, csv.gz 저장
- [ ] WBC 투수 수집, TrackMan 파일 등록
- [ ] 2025-09-03과 2026-09-02를 `stg`에 적재
- [ ] 자기 전에 두 달치 수집 실행 (하루 약 14초, 전체 약 15분 예상)

**완료 기준:** 같은 날짜를 두 번 돌려도 행 수가 같다. 2025-09-03 4,489행, 2026-09-02 4,624행.

### 2일차 12/18(금) — 표준화
- [ ] 단위, 부호, 구종, 투구 결과 변환
- [ ] TrackMan 경기 나누기 (21경기, 중복 0건)
- [ ] 세 면의 공 위치 계산 후 `core.fact_pitch` 적재
- [ ] Stats API로 선수 이름과 구장 채우기
- [ ] `docs/column_mapping.md`

**완료 기준:** 두 벤더의 우완 포심 평균을 쿼리 하나로 비교할 수 있고, 좌우 부호가 같다.

### 3일차 12/19(토) — 품질 검사와 ABS
- [ ] 검사 9개와 `ops.dq_result` 기록
- [ ] 기준 변경 감지 시연 테스트
- [ ] ABS 재판정, 8장의 기준값과 대조
- [ ] Airflow DAG: 수집 → 적재 → 표준화 → 검사 → 공개. 각 태스크는 CLI 호출
- [ ] 인덱스 전후 `EXPLAIN (ANALYZE, BUFFERS)` 기록

**완료 기준:** 기준 변경 시나리오가 FAIL로 기록되고, ABS 값이 기준값과 같다.

### 4일차 12/20(일) — API, 배포, 문서
- [ ] FastAPI 엔드포인트와 테스트
- [ ] EC2 한 대에 Docker Compose로 API와 PostgreSQL 배포. DB 포트는 열지 않고, 요금 알림을 설정
- [ ] README의 `TODO`를 실측값으로 채우기
- [ ] `docs/vendor_inquiry_en.md`: 측정면 불일치를 벤더에 문의하는 영문 1장
- [ ] 새 폴더에 클론해서 `make up && make demo` 확인

**완료 기준:** 다른 네트워크에서 API가 응답하고, README에 `TODO`가 남아 있지 않다.

---

## 11. 범위

시간이 모자라면 아래 순서로 뺀다.

1. AWS 배포 → 로컬 실행 영상이나 캡처로 대체
2. Airflow → CLI와 Makefile로 대체
3. Stats API 연동 → Statcast의 `player_name`만 사용

**절대 빼지 않는 것:** 표준화, 궤적 재계산 검사, ABS 재판정, API

**하지 않는 것:** 대시보드, 머신러닝, 실시간 스트리밍, 영상 처리, KBO 사이트 크롤링

---

## 12. 기록할 숫자

측정한 값만 README에 적는다.

| 항목 | 재는 방법 |
|---|---|
| 전체 적재 행 수, 걸린 시간 | `ops.ingest_batch` 합계, 실행 로그 |
| 초당 적재 행 수 | `COPY` 방식과 행 단위 `INSERT` 비교 |
| 투수별 조회 시간, 인덱스 전후 | `EXPLAIN (ANALYZE, BUFFERS)` 3회 중앙값 |
| 궤적 재계산 오차 중앙값 | `ops.dq_result` |
| 두 달 전체의 ABS 판정 변화율 | `mart.v_abs_judgement` |

## 13. 직접 설명할 수 있어야 하는 것

1. 측정면이 다르면 왜 공 높이가 달라지는가? (공은 떨어지면서 들어온다)
2. 도달 시간을 구하는 이차방정식에서 왜 두 해 중 하나를 고르는가?
3. 같은 날짜를 다시 적재해도 왜 중복되지 않는가?
4. 검사 기준 0.02ft는 어떻게 정했는가?
5. 벤더가 값을 나중에 수정하면 어떻게 반영되는가?
