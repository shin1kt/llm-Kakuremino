"""Office ファイル（zip の中の XML）の読み書き。

python-docx・openpyxl・python-pptx で開いて保存しなおすと、ライブラリが扱わない部分
（グラフ・画像・マクロなど）が落ちることがある。文字の置き換えだけを行うため、zip の中の
XML を直接書きかえ、ほかの部分はバイト列のまま残す。
"""

import io
import posixpath
import re
import zipfile
import zlib
from collections.abc import Iterator

from lxml import etree

from kakuremino.formats.base import FormatError

BROKEN = "Officeファイルとして読めません。ファイルが壊れていないか確かめてください"
ENCRYPTED = (
    "パスワードのかかったファイルか、古い形式（.doc / .xls / .ppt）のファイルです。"
    "パスワードを外すか、新しい形式で保存しなおしてください"
)
# 圧縮を展開すると極端に大きくなるファイル（zip 爆弾）を読まない
MAX_TOTAL_SIZE = 512 * 1024 * 1024
MAX_ENTRIES = 20000
# 暗号化した Office ファイルや古い形式は、OLE の複合ファイルになっている
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
OFFICE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

_PARSER = etree.XMLParser(
    resolve_entities=False,
    no_network=True,
    load_dtd=False,
    huge_tree=False,
    remove_blank_text=False,
)


def parse_xml(data: bytes) -> etree._Element:
    try:
        return etree.fromstring(data, _PARSER)
    except etree.XMLSyntaxError as e:
        raise FormatError(BROKEN) from e


class Package:
    """zip の中身。XML は必要になったときに解析し、保存するときに書きもどす。"""

    def __init__(self, data: bytes) -> None:
        if data.startswith(_OLE_MAGIC):
            raise FormatError(ENCRYPTED)
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(data))
            infos = self._zip.infolist()
        except (zipfile.BadZipFile, OSError, ValueError) as e:
            raise FormatError(BROKEN) from e
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL_SIZE:
            raise FormatError("ファイルが大きすぎます")
        self._infos = {i.filename: i for i in infos}
        self._xml: dict[str, etree._Element] = {}
        self._removed: set[str] = set()

    @property
    def names(self) -> list[str]:
        return [n for n in self._infos if n not in self._removed]

    def has(self, name: str) -> bool:
        return name in self._infos and name not in self._removed

    def read(self, name: str) -> bytes:
        try:
            return self._zip.read(self._infos[name])
        except (
            zipfile.BadZipFile,
            OSError,
            ValueError,
            KeyError,
            EOFError,
            zlib.error,
            NotImplementedError,
        ) as e:
            raise FormatError(BROKEN) from e

    def xml(self, name: str) -> etree._Element:
        if name not in self._xml:
            self._xml[name] = parse_xml(self.read(name))
        return self._xml[name]

    def xml_parts(self, prefix: str, suffix: str = ".xml") -> Iterator[str]:
        """prefix で始まる XML の部品を、番号の順に返す。"""
        found = [n for n in self.names if n.startswith(prefix) and n.endswith(suffix)]
        yield from sorted(found, key=_natural)

    def remove(self, name: str) -> None:
        self._removed.add(name)

    def rels(self, part: str) -> dict[str, tuple[str, str, bool]]:
        """部品の関係（rId → (種類, 参照先, 外部か)）。内部の参照先は zip の中の名前にする。"""
        folder, base = posixpath.split(part)
        name = posixpath.join(folder, "_rels", base + ".rels")
        if not self.has(name):
            return {}
        out: dict[str, tuple[str, str, bool]] = {}
        for rel in self.xml(name).iter(f"{{{REL_NS}}}Relationship"):
            target = rel.get("Target", "")
            external = rel.get("TargetMode") == "External"
            if not external:
                if target.startswith("/"):
                    target = target[1:]
                else:
                    target = posixpath.normpath(posixpath.join(folder, target))
            out[rel.get("Id", "")] = (rel.get("Type", ""), target, external)
        return out

    def save(self) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as out:
            for name, info in self._infos.items():
                if name in self._removed:
                    continue
                if name in self._xml:
                    data = etree.tostring(
                        self._xml[name], xml_declaration=True, encoding="UTF-8", standalone=True
                    )
                else:
                    data = self.read(name)
                out.writestr(info, data, compress_type=info.compress_type)
        return buf.getvalue()


def _natural(name: str) -> tuple[str, int, str]:
    m = re.fullmatch(r"(.*?)(\d*)(\.[^./]*)?", name)
    assert m is not None
    return m[1], int(m[2] or 0), name
