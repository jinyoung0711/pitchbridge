# 조회 성능: 인덱스 전후

2026-12-17에 측정했다.

## 결과

| 조회 | 인덱스 전 | 인덱스 후 | 차이 | 읽은 블록 (전 → 후) |
|---|---:|---:|---:|---:|
| 투수 요약 (구종별 평균) | 18.24ms | 1.28ms | 약 14배 | 5,114 → 664 |
| 경기 투구 목록 (50개) | 33.56ms | 0.36ms | 약 93배 | 6,614 → 103 |
| 투수 ABS 비교 (MLB, KBO) | 29.04ms | 2.54ms | 약 11배 | 6,008 → 1,630 |

블록 하나는 8KB다. 시간은 캐시 상태에 따라 흔들리지만 블록 수는 덜 흔들리므로 함께 적는다.

**결론:** 22만 행은 인덱스만으로 세 조회 모두 3ms 안에 끝난다. 파티셔닝은 하지 않는다.

## 대상 인덱스

| 인덱스 | 컬럼 | 크기 |
|---|---|---:|
| `fact_pitch_pitcher_idx` | `(pitcher_id, game_id)` | 1,680kB |
| `fact_pitch_game_idx` | `(game_id)` | 1,544kB |

`core.fact_pitch`는 220,777행, 39MB다. 두 인덱스를 더해도 테이블의 약 8%다.
기본 키와 `(source, source_pitch_key)` 유일 제약의 인덱스는 전후 모두 그대로 뒀다.

## 측정 방법

- 환경: Windows 11, Docker Desktop, PostgreSQL 16.16, `shared_buffers` 128MB(기본값)
- 운영 DB를 복사한 임시 DB에서 `VACUUM ANALYZE` 후 측정했다.
- 조회마다 한 번 실행해 캐시를 채운 뒤, `EXPLAIN (ANALYZE, BUFFERS)`를 3번 실행한 `Execution Time`의 중앙값을 쓴다.
- 투수는 2026년 투구가 가장 많은 선수(939구, 두 해 합계), 경기는 투구가 가장 많은 경기(431구)를 골랐다.
- 블록 수는 마지막 실행의 `shared hit + read`다.

```sql
-- 투수 요약
SELECT pitch_type, count(*) AS n, avg(release_speed_kmh), avg(spin_rate_rpm), avg(move_side_cm), avg(move_vert_cm)
FROM core.fact_pitch WHERE pitcher_id = :pitcher_id GROUP BY pitch_type;

-- 경기 투구 목록
SELECT * FROM core.fact_pitch WHERE game_id = :game_id AND pitch_id > 0 ORDER BY pitch_id LIMIT 50;

-- 투수 ABS 비교
SELECT count(*), count(*) FILTER (WHERE b.is_strike), count(*) FILTER (WHERE t.is_strike)
FROM mart.v_abs_judgement b JOIN mart.v_abs_judgement t USING (pitch_id)
WHERE b.pitcher_id = :pitcher_id AND b.rule_id = 'mlb_2026' AND t.rule_id = 'kbo_2026';
```

## 실행 계획 비교 (투수 요약)

위 3회와 별도로 한 번 더 실행한 결과다. 중요한 줄만 남겼다.

**인덱스 전:** 프로세스 3개가 테이블 전체를 나눠 읽고, 각각 평균 73,279행을 버린다.

```
Finalize GroupAggregate (actual time=15.828..18.171 rows=8 loops=1)
  Buffers: shared hit=5042 read=72
  ->  Gather Merge  (Workers Launched: 2)
        ->  Parallel Seq Scan on fact_pitch (actual time=0.331..12.596 rows=313 loops=3)
              Filter: (pitcher_id = '1200'::smallint)
              Rows Removed by Filter: 73279
Execution Time: 18.218 ms
```

**인덱스 후:** 인덱스에서 939구의 위치를 찾아 그 블록만 읽는다.

```
HashAggregate (actual time=1.496..1.499 rows=8 loops=1)
  Buffers: shared hit=664
  ->  Bitmap Heap Scan on fact_pitch (actual time=0.156..1.005 rows=939 loops=1)
        Heap Blocks: exact=661
        ->  Bitmap Index Scan on fact_pitch_pitcher_idx (actual time=0.075..0.075 rows=939 loops=1)
              Index Cond: (pitcher_id = '1200'::smallint)
Execution Time: 1.557 ms
```

## 읽을 때 주의할 점

- 데이터가 모두 메모리에 들어가는 크기라서, 디스크에서 읽는 상황의 차이는 재지 않았다.
- DB 안의 실행 시간이다. API 응답 시간에는 네트워크와 JSON 변환이 더 붙는다.
- 경기 투구 목록의 "인덱스 전" 시간은 경기에 따라 다르다. 기본 키 순서로 앞에서부터 훑다가 50개를 찾으면 멈추므로, 나중에 적재한 경기일수록 느리다.
- 동시 요청은 재지 않았다.
