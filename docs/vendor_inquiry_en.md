> 벤더에 데이터 문제를 문의하는 상황을 가정하고 쓴 예시다. 실제로 보내지 않았다. 수치는 모두 이 저장소의 코드로 계산했다.

# Inquiry: `plate_x` / `plate_z` reference plane in 2026 Statcast data

**Subject:** Statcast CSV: `plate_z` appears to use a different plate plane starting in 2026. Please confirm.

Hello,

We load Statcast pitch data every day and recompute each pitch's plate location from its trajectory as a quality check. In 2026 data, `plate_x` and `plate_z` match the **middle** of home plate. In 2025 data, they match the **front** edge. We would like to confirm that this change is intentional and learn exactly when it took effect.

## What we found

We computed the ball's height at each plane from `release_pos_*`, `vx0`–`vz0`, and `ax`–`az`, then compared it with `plate_z`. The table shows the median absolute difference in feet.

| Data | Pitches | Front (y = 17/12 ft) | Middle (y = 8.5/12 ft) | Back (y = 0 ft) |
|---|---:|---:|---:|---:|
| MLB, Sep 1–28, 2025 | 109,968 | **0.0025** | 0.0785 | 0.1582 |
| WBC, Mar 5–13, 2026 (14 pitchers) | 734 | 0.0751 | **0.0025** | 0.0756 |
| MLB, Sep 1–27, 2026 | 106,009 | 0.0776 | **0.0025** | 0.0780 |

`plate_x` shows the same pattern. Pitches without trajectory data are excluded.

Example pitches (heights in feet):

| Date | `game_pk` / `at_bat_number` / `pitch_number` | Type | `plate_z` | Front | Middle |
|---|---|---|---:|---:|---:|
| 2025-09-03 | 776465 / 16 / 3 | CU | 0.270 | **0.275** | 0.131 |
| 2026-09-02 | 822686 / 6 / 3 | CU | 0.461 | 0.596 | **0.466** |

## Why it matters

- The ball is still falling as it crosses the plate, so the two planes differ by about 0.08 ft (2.4 cm) in height for a typical pitch, and by more for breaking balls.
- On July 8, 2026, using the wrong plane would change the ball/strike result for 75 of 2,289 taken pitches (3.3%).
- Comparing 2025 and 2026 values directly would show a drop in pitch height that did not happen.

## Questions

1. Is the middle of the plate (y = 8.5/12 ft) the official reference plane for `plate_x` and `plate_z` in 2026?
2. What is the first game date that uses it? We have not checked games between September 28, 2025 and March 5, 2026.
3. Does it apply to every competition and level, including the WBC, spring training, and the minor leagues?
4. Do you plan to recalculate earlier seasons? If so, how will we be able to tell which rows changed?
5. Were `sz_top` and `sz_bot` redefined at the same time? In 2026 they look like fixed percentages of batter height (53.5% and 27%).
6. Could changes like this be announced in advance, or could the files include a version or reference-plane column?

## What we are doing in the meantime

We do not use `plate_x` or `plate_z` directly. We recompute the location at the front, middle, and back planes from the trajectory, and keep the reference plane for each date range in a table. If the median difference for a daily batch exceeds 0.02 ft, the batch is rejected. We can share the full list of pitches or our calculation code if that would help.

Thank you,

[Name]
[Team]

---

**Calculation.** `vx0`–`vz0` and `ax`–`az` are defined at y = 50 ft, and acceleration is treated as constant.

```
t(y)  = (-vy0 - sqrt(vy0² - 2·ay·(50 - y))) / ay
t0    = t(release_pos_y),  t1 = t(plane)
z     = release_pos_z + vz0·(t1 - t0) + ½·az·(t1² - t0²)
```
