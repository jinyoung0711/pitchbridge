"""원본을 csv.gz로 보관한다."""

import gzip
from pathlib import Path


def save_gzip(path: Path, body: bytes) -> None:
    """임시 파일에 쓴 뒤 이름을 바꾼다. 중간에 멈춰도 깨진 원본이 남지 않는다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    # mtime=0: 내용이 같으면 압축 파일의 sha256도 같다.
    tmp.write_bytes(gzip.compress(body, mtime=0))
    tmp.replace(path)
