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
