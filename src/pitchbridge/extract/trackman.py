"""TrackMan V3 공개 파일을 원본으로 등록한다.

파일은 https://data.mendeley.com/datasets/xfnz6mkdzm/3 에서 직접 받는다 (CC BY 4.0).
"""

import hashlib
import logging
from pathlib import Path

from pitchbridge.extract.raw_file import save_gzip

log = logging.getLogger(__name__)

# Mendeley가 공개한 Track_Combo.csv(Version 3)의 해시
TRACK_COMBO_V3_SHA256 = "7b7b8974107be6181dcf1880d609034ef9f7556f9fb13aec021a52d37cd0c190"


def register_track_combo(source: Path, raw_dir: Path) -> Path:
    """공식 파일과 내용이 같은지 확인하고 csv.gz로 보관한다."""
    body = source.read_bytes()
    sha256 = hashlib.sha256(body).hexdigest()
    if sha256 != TRACK_COMBO_V3_SHA256:
        raise ValueError(
            f"{source}이 Mendeley Version 3의 Track_Combo.csv와 다릅니다. "
            f".txt가 아닌 .csv를 받았는지, 엑셀로 열어 저장하지 않았는지 확인하세요. sha256={sha256}"
        )
    path = raw_dir / "trackman" / "track_combo_v3.csv.gz"
    save_gzip(path, body)
    log.info("저장: %s", path)
    return path
