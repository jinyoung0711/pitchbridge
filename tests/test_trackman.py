import gzip
import hashlib

import pytest

from pitchbridge.extract import trackman

BODY = b"PitchNo,Date\n1,10/20/2022\n"


@pytest.fixture
def source(tmp_path, monkeypatch):
    """작은 파일을 공식 파일로 취급한다."""
    monkeypatch.setattr(trackman, "TRACK_COMBO_V3_SHA256", hashlib.sha256(BODY).hexdigest())
    path = tmp_path / "Track_Combo.csv"
    path.write_bytes(BODY)
    return path


def test_register_saves_original_bytes(source, tmp_path):
    path = trackman.register_track_combo(source, tmp_path / "raw")
    assert path == tmp_path / "raw" / "trackman" / "track_combo_v3.csv.gz"
    assert gzip.decompress(path.read_bytes()) == BODY


def test_register_twice_gives_same_file(source, tmp_path):
    first = trackman.register_track_combo(source, tmp_path / "raw").read_bytes()
    second = trackman.register_track_combo(source, tmp_path / "raw").read_bytes()
    assert first == second


def test_modified_file_is_rejected(source, tmp_path):
    source.write_bytes(BODY.decode().encode("utf-16"))
    with pytest.raises(ValueError, match="Track_Combo.csv와 다릅니다"):
        trackman.register_track_combo(source, tmp_path / "raw")
    assert not (tmp_path / "raw").exists()


@pytest.mark.parametrize(
    "pitch_numbers,expected",
    [
        ([], []),
        ([1, 2, 3], [1, 1, 1]),
        ([1, 2, 1, 2, 3], [1, 1, 2, 2, 2]),
        ([1, 2, 4, 1], [1, 1, 1, 2]),  # 번호가 건너뛰어도 같은 경기
        ([1, 1], [1, 1]),  # 번호가 반복되면 나누지 않는다. 기본 키 중복으로 적재가 실패해 드러난다
    ],
)
def test_assign_game_seq(pitch_numbers, expected):
    assert trackman.assign_game_seq(pitch_numbers) == expected
