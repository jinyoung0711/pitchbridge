# PitchBridge

[![CI](https://github.com/jinyoung0711/pitchbridge/actions/workflows/ci.yml/badge.svg)](https://github.com/jinyoung0711/pitchbridge/actions/workflows/ci.yml)

**벤더마다 기준이 다른 투구 트래킹 데이터를 하나로 표준화하고, KBO ABS 존으로 다시 판정하는 데이터 파이프라인**

Statcast와 TrackMan 데이터를 수집해 같은 단위, 좌표, 측정면으로 맞춥니다. 품질 검사를 통과한 데이터만 저장하고, REST API로 제공합니다.

`Python 3.12` `PostgreSQL 16` `FastAPI` `Airflow` `Docker` `AWS EC2`

## 왜 만들었나

트래킹 데이터는 벤더마다 기준이 다릅니다. 이름이 비슷한 컬럼을 그대로 합치면 조용히 틀린 값이 됩니다.

- **Statcast는 2026년에 공 위치를 재는 면을 홈플레이트 앞면에서 중간면으로 바꿨습니다.** TrackMan은 앞면에서 잽니다. 공은 떨어지면서 들어오기 때문에 두 값은 높이가 약 2.4cm 다릅니다.
- **좌우 부호가 반대입니다.** 그대로 합치면 몸쪽과 바깥쪽이 뒤집힙니다.
- 2026년 7월 8일 MLB 15경기에서 측정면을 잘못 쓰면, 타자가 치지 않은 2,289구 중 **75구(3.3%)의 볼·스트라이크 판정이 바뀝니다.**

이 문제를 해결하면 "해외 투수의 공이 KBO에서는 어떻게 판정될까?"라는 질문에 답할 수 있습니다.

## 결과

### 1. 측정 기준 변경을 자동으로 감지

속도와 가속도로 공의 궤적을 다시 계산해 벤더가 준 위치와 비교합니다. 기준이 맞으면 오차가 1mm 미만이고, 틀리면 약 30배로 커집니다.

| 데이터 | 투구 수 | 앞면으로 계산 | 중간면으로 계산 | 실제 기준 |
|---|---:|---:|---:|---|
| Statcast 2025-09-03 | 4,489 | **0.08cm** | 2.42cm | 앞면 |
| Statcast 2026-09-02 | 4,624 | 2.38cm | **0.08cm** | 중간면 |
| TrackMan V3 | 3,344 | **0.07cm** | 2.55cm | 앞면 |

<sub>높이 오차의 절댓값 중앙값</sub>

### 2. KBO ABS 존으로 재판정

| 대상 | 치지 않은 공 | MLB 존 스트라이크 | KBO 존 스트라이크 | 볼→스트라이크 | 스트라이크→볼 |
|---|---:|---:|---:|---:|---:|
| MLB 2026-09-02 (15경기) | 2,335 | 716 | 805 | 101 | 12 |
| 곽빈, WBC 2026 | 40 | 11 | 13 | 2 | 0 |
| MLB 2026년 9월 전체 (360경기) | 54,792 | 16,670 | 18,459 | 2,190 | 401 |

MLB 2026년 9월 투구를 KBO 존으로 판정하면 **스트라이크가 10.7% 늘고, 치지 않은 공의 4.7%가 판정이 바뀝니다.** 존이 넓은데도 스트라이크가 볼로 바뀌는 공은, KBO가 확인하는 끝면에서 존 아래로 떨어진 공입니다.

### 3. 처리 성능

| 항목 | 값 |
|---|---|
| 전체 적재 (표준화와 품질 검사 포함, 다운로드 제외) | 220,777구, 53초 |
| 적재 방식 비교 (`COPY` / 행 단위 `INSERT`) | 38,585 / 734 행/초 |
| 투수별 조회 (인덱스 전 / 후) | 18.2 / 1.3 ms |

<sub>Windows 11 PC의 Docker Desktop에서 측정. 적재 방식은 하루치 4,624행을 빈 `stg` 테이블에 5번씩 넣은 중앙값입니다. 조회 측정 방법은 [`docs/performance.md`](docs/performance.md)에 있습니다.</sub>

## 구조

```mermaid
flowchart LR
  A[Statcast] --> R[raw<br/>원본 파일]
  B[TrackMan] --> R
  R --> S[stg<br/>벤더별 테이블]
  S --> C[core<br/>표준 투구 테이블]
  C --> Q{품질 검사}
  Q -->|통과| M[mart<br/>ABS 재판정]
  Q -->|실패| F[적재 중단<br/>결과 기록]
  M --> P[FastAPI]
```

- **다시 실행해도 같은 결과:** 같은 날짜를 여러 번 적재해도 중복되지 않고, 벤더가 수정한 값은 갱신됩니다.
- **규정은 테이블로 관리:** 측정 기준과 ABS 규정이 바뀌면 코드를 고치지 않고 행을 추가합니다.
- **세 면의 공 위치를 미리 계산:** 새 ABS 규정을 추가해도 투구를 다시 계산하지 않고 SQL로 판정합니다.

## 표준 규격

| 항목 | 표준 | Statcast | TrackMan |
|---|---|---|---|
| 좌우 방향 | 포수 시점, 1루 쪽 + | 그대로 | × −1 |
| 공 위치 | 앞면, 중간면, 끝면 모두 저장 | 궤적 재계산 | 궤적 재계산 |
| 거리 | cm | ft | ft |
| 무브먼트 | cm | ft | inch |
| 속도 | km/h | mph | mph |
| 구종 | 12개 코드 | `FF`, `KC` 등 | `Four-Seam`, `Curveball` 등 |

전체 매핑은 [`docs/column_mapping.md`](docs/column_mapping.md)에 있습니다. 측정면 변경을 벤더에 확인하는 문의서 예시는 [`docs/vendor_inquiry_en.md`](docs/vendor_inquiry_en.md)에 있습니다.

## 실행

Docker와 Make가 필요합니다.

```bash
git clone https://github.com/jinyoung0711/pitchbridge.git
cd pitchbridge
cp .env.example .env
make up      # PostgreSQL과 API 실행
make demo    # 하루치 데이터 적재 후 API 호출
```

API 문서: http://localhost:8000/docs

로컬에서 특정 날짜만 적재하려면 (Python 3.12와 [uv](https://docs.astral.sh/uv/) 필요):

```bash
uv sync
uv run python -m pitchbridge.cli run --source statcast --date 2026-09-02
```

## API

| 경로 | 설명 |
|---|---|
| `GET /health` | DB 연결 확인 |
| `GET /pitchers/{player_id}/summary` | 구종별 투구 수, 구속, 회전수, 무브먼트 |
| `GET /games/{game_id}/pitches` | 경기별 투구 목록 |
| `GET /pitchers/{player_id}/abs` | 두 ABS 규정의 판정 비교 |
| `GET /quality/results` | 품질 검사 결과 |

`make demo`를 마친 새 DB에서 곽빈의 `player_id`는 10입니다.

```bash
curl "http://localhost:8000/pitchers/10/abs?base=mlb_2026&target=kbo_2026"
```

```json
{
  "player_id": 10,
  "full_name": "Been Gwak",
  "n": 40,
  "excluded": 2,
  "base": {"rule_id": "mlb_2026", "strikes": 11},
  "target": {"rule_id": "kbo_2026", "strikes": 13},
  "ball_to_strike": 2,
  "strike_to_ball": 0
}
```

## 한계

- **KBO 공식 판정이 아닙니다.** 공개된 규정으로 만든 근사 계산입니다. 끝면 1.5cm 하향과 공 일부만 걸쳐도 스트라이크라는 기준은 2024년 보도를 근거로 했습니다.
- 공 일부가 아니라 공 중심을 기준으로 하면 스트라이크 수가 크게 줄어듭니다. 결과가 이 가정에 민감합니다.
- 타자 키는 2026년 Statcast 존 값에서 역산했습니다. 그 전 데이터는 ABS 재판정에 쓰지 않습니다.
- 존 값이 서로 맞지 않는 투구는 판정에서 빼고, API의 `excluded`에 개수를 표시합니다.
- KBO 경기의 트래킹 원본은 공개된 자료를 찾지 못해 사용하지 않았습니다.

## 앞으로의 계획

지금의 한계를 하나씩 없애는 순서로 개발하고 있습니다.

**1. 매일 믿고 돌릴 수 있게**
- [x] GitHub Actions로 푸시할 때마다 코드 검사와 테스트 실행
- [ ] 최근 며칠을 다시 수집해, 경기 중에 받은 파일과 나중에 수정된 값을 반영
- [ ] 벤더가 원본에서 삭제한 투구 찾기
- [ ] 품질 검사 실패 알림

**2. 분석을 깊게**
- [ ] KBO 존에서 유리해지거나 불리해지는 투수와 구종 비교. 표본 크기에 따른 오차 범위를 함께 표시
- [ ] 공 일부 기준 같은 가정을 바꾸면 결과가 얼마나 달라지는지 확인

**3. 규모 키우기**
- [ ] 2026년 시즌 전체로 확대하고, 파티셔닝이 필요한지 측정해서 결정
- [ ] 이름으로 선수 찾기, DB 연결 재사용, HTTPS
- [ ] 세 번째 벤더 데이터를 추가해 표준 규격 검증

## 데이터 출처

- **Statcast, MLB Stats API:** © MLB Advanced Media, L.P. 개인적, 비상업적 학습 목적으로만 사용했습니다. 이 저장소에는 원본 데이터가 없고, [이용 조건](http://gdx.mlb.com/components/copyright.txt)에 따라 각자 수집해야 합니다.
- **TrackMan V3:** Pifer, N. D. (2024). *Optical Tracking Data from College Baseball Scrimmages* (Version 3) [Data set]. Mendeley Data. https://doi.org/10.17632/xfnz6mkdzm.3 ([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). 단위, 부호, 구종 이름을 변환해 사용했습니다.
- **KBO ABS 규정:** [KBO 2026 주요 규정·규칙](https://www.koreabaseball.com/Kbo/League/GameManage2026.aspx)

이 프로젝트는 MLB, KBO, TrackMan과 관련이 없습니다. 코드는 MIT 라이선스입니다.
