"""テキストの読み込みと、本人だけが読める形での保存。"""

import os
import tempfile
from pathlib import Path


class DecodeError(Exception):
    """文字コードを判別できない。"""


def decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp932"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DecodeError("文字コードを判別できません（UTF-8 か Shift_JIS にしてください）")


def write_private(path: Path, data: bytes) -> None:
    """権限 0600 で書き込む。途中で失敗しても、元のファイルは壊さない。"""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
