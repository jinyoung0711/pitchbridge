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
