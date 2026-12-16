"""실제 투구로 확인한 기준값. 벤더가 준 공 위치를 0.02ft 안에서 재현해야 한다."""

import pytest

from pitchbridge.trajectory import Y_FRONT, Y_MID, position_at

TOL = 0.02
CASES = [
    # (설명, 측정면, 시작 위치 x y z, 속도, 가속도, 벤더가 준 x z)
    (
        "statcast 2025 ST",
        Y_FRONT,
        (-2.81, 54.28, 5.7),
        (2.836595, -118.811715, 0.536587),
        (12.782537, 25.088601, -30.250426),
        (-0.328869, 3.193436),
    ),
    (
        "statcast 2025 FF",
        Y_FRONT,
        (-2.78, 53.93, 5.47),
        (8.011324, -134.722819, -0.207955),
        (-10.632955, 29.143802, -18.503521),
        (-0.281653, 4.088155),
    ),
    (
        "statcast 2026 FF",
        Y_MID,
        (-1.6, 54.35, 5.87),
        (1.352754, -141.023681, -6.157238),
        (-11.244287, 34.486048, -9.650717),
        (-1.808249, 2.786405),
    ),
    (
        "statcast 2026 CH",
        Y_MID,
        (-1.56, 54.16, 5.88),
        (2.115379, -125.673167, -7.340324),
        (-16.293158, 26.780643, -22.39559),
        (-1.982435, 0.757487),
    ),
    # TrackMan의 PlateLocSide는 부호를 뒤집어 비교한다.
    (
        "trackman SL",
        Y_FRONT,
        (-0.55949, 50, 5.28124),
        (1.54684, -116.03454, -1.11552),
        (6.86087, 24.21574, -33.80643),
        (0.77511, 1.54649),
    ),
    (
        "trackman SI",
        Y_FRONT,
        (-0.55916, 50, 5.09818),
        (2.16222, -130.96974, -4.87824),
        (-16.57056, 30.65711, -20.94158),
        (-0.95868, 1.6228),
    ),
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
