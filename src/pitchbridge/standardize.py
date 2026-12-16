"""벤더별 투구 한 건을 표준 규격으로 바꾼다. 거리 cm, 속도 km/h, 좌표는 포수 시점(1루 쪽 +).

입력은 stg 테이블의 한 행이다. DB나 네트워크에 접근하지 않으며,
구종 매핑(core.pitch_type_map)과 좌우 부호(core.source_spec)는 인자로 받는다.
"""

from collections.abc import Mapping
from typing import Any

MPH_TO_KMH = 1.609344
FT_TO_CM = 30.48
IN_TO_CM = 2.54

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
