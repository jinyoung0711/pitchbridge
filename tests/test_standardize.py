from datetime import date

import numpy as np
import pytest
from test_trajectory import CASES

from pitchbridge.standardize import (
    batter_height_cm,
    plate_location,
    standardize_hand,
    standardize_statcast,
    standardize_trackman,
)

STATCAST = {
    "game_pk": 776135,
    "at_bat_number": 12,
    "pitch_number": 3,
    "inning": 2,
    "balls": 1,
    "strikes": 2,
    "outs_when_up": 1,
    "pitch_type": "KC",
    "description": "blocked_ball",
    "release_speed": 100.0,
    "release_spin_rate": 2400.0,
    "spin_axis": 210.0,
    "release_pos_x": -2.0,
    "release_pos_z": 6.0,
    "release_extension": 6.5,
    "pfx_x": -0.5,
    "pfx_z": 1.0,
}
TRACKMAN = {
    "game_seq": 21,
    "pitch_no": 115,
    "inning": 5,
    "balls": 0,
    "strikes": 1,
    "outs": 2,
    "auto_pitch_type": "Four-Seam",
    "pitch_call": "StrikeCalled",
    "rel_speed": 100.0,
    "spin_rate": 2400.0,
    "spin_axis": 210.0,
    "rel_side": 2.0,
    "rel_height": 6.0,
    "extension": 6.5,
    "horz_break": 6.0,
    "induced_vert_break": 12.0,
}
# 두 벤더의 같은 투구. 단위와 부호만 다르므로 표준 값은 같아야 한다.
SAME_PITCH = {
    "release_speed_kmh": 160.9344,
    "spin_rate_rpm": 2400.0,
    "spin_axis_deg": 210.0,
    "release_side_cm": -60.96,
    "release_height_cm": 182.88,
    "extension_cm": 198.12,
    "move_side_cm": -15.24,
    "move_vert_cm": 30.48,
}


def statcast(**values):
    return standardize_statcast(STATCAST | values, {"KC": "CU"}, side_sign=1)


def trackman(**values):
    return standardize_trackman(TRACKMAN | values, {"Four-Seam": "FF"}, side_sign=-1)


@pytest.mark.parametrize("result", [statcast(), trackman()], ids=["statcast", "trackman"])
def test_same_pitch_gives_same_standard_values(result):
    assert {name: result[name] for name in SAME_PITCH} == pytest.approx(SAME_PITCH)


def test_statcast_labels_and_count():
    result = statcast()
    assert result["source_pitch_key"] == "776135-12-3"
    assert (result["pitch_type"], result["pitch_call"]) == ("CU", "BALL")
    assert (result["inning"], result["balls"], result["strikes"], result["outs"]) == (2, 1, 2, 1)


def test_trackman_labels_and_count():
    result = trackman()
    assert result["source_pitch_key"] == "21-115"
    assert (result["pitch_type"], result["pitch_call"]) == ("FF", "CALLED_STRIKE")
    assert (result["inning"], result["balls"], result["strikes"], result["outs"]) == (5, 0, 1, 2)


@pytest.mark.parametrize(
    "description,expected",
    [
        ("ball", "BALL"),
        ("called_strike", "CALLED_STRIKE"),
        ("foul_tip", "SWINGING_STRIKE"),
        ("foul_bunt", "FOUL"),
        ("hit_into_play", "IN_PLAY"),
        ("hit_by_pitch", "HBP"),
        ("automatic_ball", "NO_PITCH"),
        ("pitchout", "OTHER"),
    ],
)
def test_statcast_pitch_call(description, expected):
    assert statcast(description=description)["pitch_call"] == expected


@pytest.mark.parametrize("call,expected", [("BallinDirt", "BALL"), ("InPlay", "IN_PLAY"), ("BallIntentional", "OTHER")])
def test_trackman_pitch_call(call, expected):
    assert trackman(pitch_call=call)["pitch_call"] == expected


@pytest.mark.parametrize("code", [None, "UN"])
def test_missing_or_unmapped_pitch_type_is_unknown(code):
    assert statcast(pitch_type=code)["pitch_type"] == "UNKNOWN"
    assert trackman(auto_pitch_type=code)["pitch_type"] == "UNKNOWN"


def test_missing_tracking_values_stay_null():
    assert statcast(release_speed=None)["release_speed_kmh"] is None
    assert trackman(horz_break=None)["move_side_cm"] is None


@pytest.mark.parametrize("value,expected", [("R", "R"), ("Left", "L"), ("Undefined", None), (None, None)])
def test_standardize_hand(value, expected):
    assert standardize_hand(value) == expected


def locate(cases):
    trajectory = np.array([[*p, *v, *a] for _, _, p, v, a, _ in cases], dtype=float).T
    planes = np.array([plane for _, plane, *_ in cases])
    vendor_z = np.array([expected[1] for *_, expected in cases])
    return plate_location(trajectory, planes, vendor_z)


def test_plate_location_uses_each_pitch_own_plane():
    """앞면으로 잰 투구와 중간면으로 잰 투구가 섞여 있어도 오차가 작아야 한다."""
    result = locate(CASES)
    assert (result["plate_residual_cm"] < 0.02 * 30.48).all()
    # 공은 떨어지면서 들어오므로 앞면, 중간면, 끝면 순서로 낮아진다.
    assert (result["plate_z_front_cm"] > result["plate_z_mid_cm"]).all()
    assert (result["plate_z_mid_cm"] > result["plate_z_back_cm"]).all()


def test_plate_location_keeps_side_sign_of_trajectory():
    """TrackMan의 x0는 이미 포수 시점이라 부호를 바꾸지 않는다."""
    slider = next(case for case in CASES if case[0] == "trackman SL")
    assert locate([slider])["plate_x_front_cm"][0] == pytest.approx(0.77511 * 30.48, abs=0.02 * 30.48)


def test_plate_location_is_nan_without_tracking():
    result = plate_location([np.array([np.nan])] * 9, np.array([17 / 12]), np.array([np.nan]))
    assert all(np.isnan(values).all() for values in result.values())


@pytest.mark.parametrize(
    "sz_top,sz_bot,day,expected",
    [
        (3.21, 1.62, date(2026, 3, 8), 182.88),
        (3.21, 1.62, date(2025, 12, 31), None),  # 값이 맞아도 2025년까지는 사람이 정한 존이다
        (3.21, 1.70, date(2026, 3, 8), None),
        (None, 1.62, date(2026, 3, 8), None),
    ],
    ids=["ok", "before_2026", "inconsistent", "missing"],
)
def test_batter_height(sz_top, sz_bot, day, expected):
    height = batter_height_cm(sz_top, sz_bot, day, top_pct=0.535, bottom_pct=0.27)
    assert height == (None if expected is None else pytest.approx(expected))
