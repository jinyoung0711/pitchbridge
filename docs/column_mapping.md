# 컬럼 매핑

Statcast와 TrackMan V3의 컬럼을 표준 테이블(`core`)로 바꾸는 규칙이다.

- **변환 코드:** [`standardize.py`](../src/pitchbridge/standardize.py), [`load.py`](../src/pitchbridge/load.py)
- **기준 테이블:** [`seed.sql`](../db/seed.sql)의 `core.source_spec`(측정면, 좌우 부호), `core.pitch_type_map`(구종), `core.abs_rule`(존 비율)
- **건수의 범위:** MLB 2025년 9월과 2026년 9월 216,694구, WBC 투수 14명 739구, TrackMan 3,344구 (2026-12-17 적재 기준)

## 표준 규격

| 항목 | 표준 |
|---|---|
| 거리 | cm |
| 속도 | km/h |
| 회전수 / 각도 | rpm / 도 |
| 원점 | 홈플레이트 뒤쪽 꼭짓점의 지면 |
| 좌우 | 포수 시점, 1루 쪽이 + |
| 상하 | 위쪽이 + |
| 값 없음 | NULL |

## 투구: `core.fact_pitch`

### 식별자와 볼카운트

| 표준 컬럼 | Statcast | TrackMan | 변환 |
|---|---|---|---|
| `source_pitch_key` | `game_pk`, `at_bat_number`, `pitch_number` | `game_seq`, `PitchNo` | `-`로 연결 |
| `inning` | `inning` | `Inning` | 그대로 |
| `balls` | `balls` | `Balls` | 그대로 |
| `strikes` | `strikes` | `Strikes` | 그대로 |
| `outs` | `outs_when_up` | `Outs` | 그대로 |

TrackMan 공개 파일에는 경기 ID가 없다. 파일 순서대로 읽으며 `PitchNo`가 줄어드는 지점마다 경기를 나눠 `game_seq`를 만든다.

### 릴리스와 무브먼트

| 표준 컬럼 | Statcast | TrackMan | Statcast 변환 | TrackMan 변환 |
|---|---|---|---|---|
| `release_speed_kmh` | `release_speed` (mph) | `RelSpeed` (mph) | × 1.609344 | × 1.609344 |
| `spin_rate_rpm` | `release_spin_rate` | `SpinRate` | 그대로 | 그대로 |
| `spin_axis_deg` | `spin_axis` | `SpinAxis` | 그대로 | 그대로 |
| `release_side_cm` | `release_pos_x` (ft) | `RelSide` (ft) | × 30.48 | × 30.48 **× −1** |
| `release_height_cm` | `release_pos_z` (ft) | `RelHeight` (ft) | × 30.48 | × 30.48 |
| `extension_cm` | `release_extension` (ft) | `Extension` (ft) | × 30.48 | × 30.48 |
| `move_side_cm` | `pfx_x` (ft) | `HorzBreak` (**in**) | × 30.48 | × 2.54 **× −1** |
| `move_vert_cm` | `pfx_z` (ft) | `InducedVertBreak` (**in**) | × 30.48 | × 2.54 |

### 공 위치

벤더가 준 공 위치는 저장하지 않는다. 재는 면이 벤더와 연도마다 달라서, 궤적으로 세 면의 위치를 다시 계산한다.

| 표준 컬럼 | 면 | 홈플레이트 뒤쪽 꼭짓점에서의 거리 |
|---|---|---|
| `plate_x_front_cm`, `plate_z_front_cm` | 앞면 | 17/12 ft |
| `plate_x_mid_cm`, `plate_z_mid_cm` | 중간면 | 8.5/12 ft |
| `plate_z_back_cm` | 끝면 | 0 ft |

| 계산에 쓰는 값 | Statcast | TrackMan |
|---|---|---|
| 시작 위치 (ft) | `release_pos_x`, `release_pos_y`, `release_pos_z` | `x0`, `y0`, `z0` |
| 50ft 지점의 속도 (ft/s) | `vx0`, `vy0`, `vz0` | `vx0`, `vy0`, `vz0` |
| 가속도 (ft/s²) | `ax`, `ay`, `az` | `ax0`, `ay0`, `az0` |

`plate_residual_cm`은 벤더가 잰 면에서 다시 계산한 높이와 벤더 값의 차이(절댓값)다.

| 벤더 | 비교하는 높이 | 벤더가 잰 면 | 오차 중앙값 |
|---|---|---|---|
| Statcast 2025년까지 | `plate_z` | 앞면 | 0.0025ft |
| Statcast 2026년부터 | `plate_z` | 중간면 | 0.0025ft |
| TrackMan | `PlateLocHeight` | 앞면 | 0.0022ft |

같은 투구라도 앞면과 중간면의 높이는 중앙값으로 Statcast 2.38cm, TrackMan 2.50cm 다르다.

### 타자 키

| 표준 컬럼 | Statcast | TrackMan |
|---|---|---|
| `batter_height_cm` | `sz_top` ÷ 0.535 × 30.48 | 없음 (NULL) |

2026년부터만 계산한다. `sz_top` ÷ 0.535와 `sz_bot` ÷ 0.27의 차이가 0.01ft를 넘으면 NULL이다. 두 비율은 `core.abs_rule`의 `mlb_2026` 행에서 읽는다.

## 구종: `pitch_type`

| 표준 | Statcast `pitch_type` | TrackMan `AutoPitchType` |
|---|---|---|
| `FF` 포심 | `FF` | `Four-Seam` |
| `SI` 싱커 | `SI` | `Sinker` |
| `FC` 커터 | `FC` | `Cutter` |
| `SL` 슬라이더 | `SL` | `Slider` |
| `ST` 스위퍼 | `ST` | |
| `SV` 슬러브 | `SV` | |
| `CU` 커브 | `CU`, `KC`, `CS` | `Curveball` |
| `CH` 체인지업 | `CH` | `Changeup` |
| `FS` 스플리터 | `FS`, `FO` | `Splitter` |
| `KN` 너클볼 | `KN` | |
| `OTHER` | `FA`, `EP`, `SC`, `PO` | `Other` |
| `UNKNOWN` | 빈 값, 표에 없는 코드 | 빈 값, 표에 없는 코드 |

- TrackMan은 스위퍼를 나누지 않는다. 벤더끼리 비교할 때는 `SL`, `ST`, `SV`를 묶는다.
- `TaggedPitchType`(수동 태그)은 포심과 싱커를 대부분 `Fastball`로 적어 쓰지 않는다.

## 투구 결과: `pitch_call`

| 표준 | Statcast `description` | TrackMan `PitchCall` |
|---|---|---|
| `BALL` | `ball`, `blocked_ball` | `BallCalled`, `BallinDirt` |
| `CALLED_STRIKE` | `called_strike` | `StrikeCalled` |
| `SWINGING_STRIKE` | `swinging_strike`, `swinging_strike_blocked`, `missed_bunt`, `foul_tip` | `StrikeSwinging` |
| `FOUL` | `foul`, `foul_bunt` | `FoulBall` |
| `IN_PLAY` | `hit_into_play` | `InPlay` |
| `HBP` | `hit_by_pitch` | `HitByPitch` |
| `NO_PITCH` | `automatic_ball`, `automatic_strike` | |
| `OTHER` | 표에 없는 값 | 표에 없는 값 |

ABS 재판정은 `BALL`과 `CALLED_STRIKE`만 대상으로 한다.

## 선수와 경기

| 표준 컬럼 | Statcast | TrackMan |
|---|---|---|
| `dim_player.source_player_id` | `pitcher`, `batter` | `PitcherId`, `BatterId` |
| `dim_player.throws` | `p_throws`, 없으면 Stats API `pitchHand` | `PitcherThrows` (`Right` → `R`, `Left` → `L`) |
| `dim_player.full_name` | Stats API `fullName` | 없음 (익명 데이터) |
| `dim_player.bats` | Stats API `batSide` | 아직 채우지 않음 |
| `dim_game.source_game_id` | `game_pk` | `game_seq` |
| `dim_game.competition` | `MLB` 또는 `WBC` (수집한 주소로 구분) | `COLLEGE` |
| `dim_game.game_date` | `game_date` | NULL (익명화된 날짜) |
| `dim_game.home_team`, `away_team` | `home_team`, `away_team` | NULL |
| `dim_game.venue_name` | Stats API `venue.name` | 없음 |

WBC의 `game_type`은 MLB 포스트시즌과 같은 코드를 써서 대회를 구분할 수 없다. 그래서 `competition`을 따로 둔다.

## 부호를 확인한 방법

우완 포심은 포수가 볼 때 3루 쪽에서 나와 3루 쪽으로 휜다. 1루 쪽이 +인 좌표에서는 둘 다 음수여야 한다.

| 우완 포심 중앙값 | Statcast | TrackMan 원본 | TrackMan 변환 후 |
|---|---:|---:|---:|
| 릴리스 좌우 | −55.8cm | +43.0cm | −43.0cm |
| 좌우 무브먼트 | −20.1cm | +18.5cm | −18.5cm |

**TrackMan의 `x0`, `vx0`, `ax0`는 부호를 바꾸지 않는다.** 값이 있는 3,339구 중 3,334구에서 `x0`와 `RelSide`의 부호가 반대였다. `x0`는 이미 포수 시점이다.

## 실제 데이터에서 발견한 예외

### Statcast

| 예외 | 건수 | 처리 |
|---|---:|---|
| 자동 판정(`automatic_ball`, `automatic_strike`)이라 궤적이 없음 | 685 | `NO_PITCH`, 공 위치는 NULL |
| 실제로 던졌지만 궤적이 없음 (모두 2026년 MLB) | 23 | 공 위치는 NULL, ABS 재판정에서 빠짐 |
| 구종이 비어 있음 | 722 | `UNKNOWN` |
| 표에 없는 구종 `UN` | 6 | `UNKNOWN` |
| 표에 없는 결과 `pitchout`, `bunt_foul_tip` | 15, 8 | `OTHER`, ABS 재판정에서 빠짐 |
| 2026년 투구에 존 값이 없음 | 352 | 타자 키는 NULL |
| WBC에서 존 상단과 하단이 서로 다른 키를 가리킴 | 23 | 타자 키는 NULL, ABS 재판정에서 빠짐 |
| 2025년 존 값이 우연히 2026년 비율과 맞음 | 396 | 날짜 조건으로 막음, 타자 키는 NULL |

### TrackMan

| 예외 | 건수 | 처리 |
|---|---:|---|
| `PitcherThrows`가 `Undefined` | 95 | NULL. 같은 투수의 다른 투구에 값이 있으면 그 값을 씀 |
| `BatterSide`가 `Undefined` | 67 | `stg`에만 보관 |
| 날짜가 `1/4/1900` | 5 | 날짜를 쓰지 않으므로 영향 없음 |
| 궤적이 없음 | 5 | 공 위치는 NULL |
| `AutoPitchType`이 비어 있음 | 6 | `UNKNOWN` |

## 주의할 점

- **무브먼트는 다시 계산하지 않는다.** 두 벤더 모두 단순한 궤적 계산과 중앙값으로 0.7~1.2인치 차이가 난다. 벤더 내부의 계산 방식이 다르기 때문으로 보이며, 단위와 부호만 바꾼다.
- **`stg`에는 원본 단위와 값을 그대로 둔다.** `Undefined`나 잘못된 날짜도 `stg`에 남아 있다.
