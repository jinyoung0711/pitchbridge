"""벤더별 투구 한 건을 표준 규격으로 바꾼다. 거리 cm, 속도 km/h, 좌표는 포수 시점(1루 쪽 +).

입력은 stg 테이블의 한 행이다. DB나 네트워크에 접근하지 않으며,
구종 매핑(core.pitch_type_map)과 좌우 부호(core.source_spec)는 인자로 받는다.
"""

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

import numpy as np

from pitchbridge.trajectory import Y_BACK, Y_FRONT, Y_MID, position_at

MPH_TO_KMH = 1.609344
FT_TO_CM = 30.48
IN_TO_CM = 2.54

# 2026년부터 Statcast의 존 값은 타자 키의 비율이다. 그 전에는 사람이 정해 키를 역산할 수 없다.
HEIGHT_ZONE_FROM = date(2026, 1, 1)
HEIGHT_TOLERANCE_FT = 0.01

STATCAST_CALLS = {
    "ball": "BALL",
    "blocked_ball": "BALL",
    "called_strike": "CALLED_STRIKE",
    "swinging_strike": "SWINGING_STRIKE",
    "swinging_strike_blocked": "SWINGING_STRIKE",
    "missed_bunt": "SWINGING_STRIKE",
    "foul_tip": "SWINGING_STRIKE",
    "foul": "FOUL",
    "foul_bunt": "FOUL",
    "hit_into_play": "IN_PLAY",
    "hit_by_pitch": "HBP",
    "automatic_ball": "NO_PITCH",
    "automatic_strike": "NO_PITCH",
}
TRACKMAN_CALLS = {
    "BallCalled": "BALL",
    "BallinDirt": "BALL",
    "StrikeCalled": "CALLED_STRIKE",
    "StrikeSwinging": "SWINGING_STRIKE",
    "FoulBall": "FOUL",
    "InPlay": "IN_PLAY",
    "HitByPitch": "HBP",
}
HANDS = {"R": "R", "L": "L", "Right": "R", "Left": "L"}


def scale(value: float | None, factor: float) -> float | None:
    return None if value is None else value * factor


def standardize_hand(value: str | None) -> str | None:
    """투수의 손과 타석 방향. Undefined처럼 알 수 없는 값은 NULL."""
    return HANDS.get(value)


def standardize_statcast(row: Mapping[str, Any], pitch_types: Mapping[str, str], side_sign: int) -> dict[str, Any]:
    return {
        "source_pitch_key": f"{row['game_pk']}-{row['at_bat_number']}-{row['pitch_number']}",
        "inning": row["inning"],
        "balls": row["balls"],
        "strikes": row["strikes"],
        "outs": row["outs_when_up"],
        "pitch_type": pitch_types.get(row["pitch_type"], "UNKNOWN"),
        "pitch_call": STATCAST_CALLS.get(row["description"], "OTHER"),
        "release_speed_kmh": scale(row["release_speed"], MPH_TO_KMH),
        "spin_rate_rpm": row["release_spin_rate"],
        "spin_axis_deg": row["spin_axis"],
        "release_side_cm": scale(row["release_pos_x"], FT_TO_CM * side_sign),
        "release_height_cm": scale(row["release_pos_z"], FT_TO_CM),
        "extension_cm": scale(row["release_extension"], FT_TO_CM),
        "move_side_cm": scale(row["pfx_x"], FT_TO_CM * side_sign),
        "move_vert_cm": scale(row["pfx_z"], FT_TO_CM),
    }


def standardize_trackman(row: Mapping[str, Any], pitch_types: Mapping[str, str], side_sign: int) -> dict[str, Any]:
    """릴리스 위치는 피트, 무브먼트는 인치로 들어온다."""
    return {
        "source_pitch_key": f"{row['game_seq']}-{row['pitch_no']}",
        "inning": row["inning"],
        "balls": row["balls"],
        "strikes": row["strikes"],
        "outs": row["outs"],
        "pitch_type": pitch_types.get(row["auto_pitch_type"], "UNKNOWN"),
        "pitch_call": TRACKMAN_CALLS.get(row["pitch_call"], "OTHER"),
        "release_speed_kmh": scale(row["rel_speed"], MPH_TO_KMH),
        "spin_rate_rpm": row["spin_rate"],
        "spin_axis_deg": row["spin_axis"],
        "release_side_cm": scale(row["rel_side"], FT_TO_CM * side_sign),
        "release_height_cm": scale(row["rel_height"], FT_TO_CM),
        "extension_cm": scale(row["extension"], FT_TO_CM),
        "move_side_cm": scale(row["horz_break"], IN_TO_CM * side_sign),
        "move_vert_cm": scale(row["induced_vert_break"], IN_TO_CM),
    }


def plate_location(trajectory: Sequence[Any], vendor_plane_y_ft: Any, vendor_z_ft: Any) -> dict[str, np.ndarray]:
    """세 면의 공 위치와, 벤더가 잰 면에서 다시 계산한 높이의 오차(절댓값). 값이 없는 투구는 NaN.

    trajectory는 (x, y, z, vx, vy, vz, ax, ay, az) 배열이며 이미 포수 시점이다. 부호를 바꾸지 않는다.
    """
    x_front, z_front = position_at(Y_FRONT, *trajectory)
    x_mid, z_mid = position_at(Y_MID, *trajectory)
    _, z_back = position_at(Y_BACK, *trajectory)
    _, z_vendor_plane = position_at(vendor_plane_y_ft, *trajectory)
    return {
        "plate_x_front_cm": x_front * FT_TO_CM,
        "plate_z_front_cm": z_front * FT_TO_CM,
        "plate_x_mid_cm": x_mid * FT_TO_CM,
        "plate_z_mid_cm": z_mid * FT_TO_CM,
        "plate_z_back_cm": z_back * FT_TO_CM,
        "plate_residual_cm": np.abs(z_vendor_plane - np.asarray(vendor_z_ft, float)) * FT_TO_CM,
    }


def batter_height_cm(
    sz_top_ft: float | None, sz_bot_ft: float | None, game_date: date, top_pct: float, bottom_pct: float
) -> float | None:
    """존 상단과 하단에서 타자 키를 역산한다. 두 값이 서로 다른 키를 가리키면 NULL."""
    if game_date < HEIGHT_ZONE_FROM or sz_top_ft is None or sz_bot_ft is None:
        return None
    height_ft = sz_top_ft / top_pct
    if abs(height_ft - sz_bot_ft / bottom_pct) > HEIGHT_TOLERANCE_FT:
        return None
    return height_ft * FT_TO_CM
