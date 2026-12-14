"""スキャンしたページの OCR（実装計画 §8.4）。

ページの画像（PNG）を受けとり、行ごとの文字と、1文字ずつの位置（画像のピクセル）を返す。
PDF のライブラリには依存しない。

- Tesseract（既定）：`tesseract` コマンドに標準入力で画像を渡す。画像を一時ファイルに書かない。
- Ollama のビジョンモデル（代替）：文字起こしだけをさせる。文字の位置は分からない。
"""

import base64
import hashlib
import re
import shutil
import subprocess
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Protocol

from kakuremino.config import Config
from kakuremino.formats.base import FormatError

BBox = tuple[float, float, float, float]  # x0, y0, x1, y1（ピクセル）
OCR_DPI = 300
OCR_LANGS = "jpn+jpn_vert"
TIMEOUT_SEC = 120
VISION_PROMPT = (
    "この画像の文字を、そのまま書き起こしてください。行ごとに改行し、説明や要約は書かないで"
    "ください。読めない文字は飛ばしてください。"
)


class OcrError(FormatError):
    """OCR を実行できない。文面は利用者にそのまま見せる（原文を含めない）。"""


@dataclass(frozen=True)
class OcrLine:
    text: str
    # 1文字ずつの位置（text と同じ長さ。空白は None）。位置の分からない OCR では空
    boxes: list[BBox | None] = field(default_factory=list)
    # 同じ段落の行は同じ番号
    block: int = 0

    @property
    def bbox(self) -> BBox | None:
        found = [b for b in self.boxes if b is not None]
        if not found:
            return None
        return (
            min(b[0] for b in found),
            min(b[1] for b in found),
            max(b[2] for b in found),
            max(b[3] for b in found),
        )


class OcrEngine(Protocol):
    name: str
    # 文字の位置が分かるか（マスク済みPDFの黒塗りに要る）
    locates: bool

    def read(self, png: bytes) -> list[OcrLine]: ...


@dataclass(frozen=True)
class _Word:
    text: str
    box: BBox
    key: tuple[int, int, int]  # ブロック・段落・行


def _char_boxes(word: _Word) -> list[BBox | None]:
    """語の箱を、文字の数で等分する。縦長の語は縦書きとみなして上から分ける。"""
    x0, y0, x1, y1 = word.box
    n = len(word.text)
    vertical = (y1 - y0) > (x1 - x0) * 1.5 and n > 1
    boxes: list[BBox | None] = []
    for i in range(n):
        if vertical:
            step = (y1 - y0) / n
            boxes.append((x0, y0 + step * i, x1, y0 + step * (i + 1)))
        else:
            step = (x1 - x0) / n
            boxes.append((x0 + step * i, y0, x0 + step * (i + 1), y1))
    return boxes


def _lines(words: list[_Word]) -> list[OcrLine]:
    """語を行にまとめる。語のあいだは、すき間が文字の高さの半分より広いときだけ空白にする。

    英数字どうしの語のあいだは、ふつうの空白の幅（高さの1割より広い）でも空白にする
    （Tesseract は英語の語を空白で分けるため）。"""
    rows: OrderedDict[tuple[int, int, int], list[_Word]] = OrderedDict()
    for word in words:
        rows.setdefault(word.key, []).append(word)
    lines = []
    for key, row in rows.items():
        text, boxes = "", list[BBox | None]()
        height = max(w.box[3] - w.box[1] for w in row)
        for prev, word in zip([None, *row], row, strict=False):
            gap = word.box[0] - prev.box[2] if prev is not None else 0.0
            latin = prev is not None and prev.text[-1].isascii() and word.text[0].isascii()
            if prev is not None and gap > height * (0.1 if latin else 0.5):
                text += " "
                boxes.append(None)
            text += word.text
            boxes += _char_boxes(word)
        lines.append(OcrLine(text, boxes, key[0]))
    return lines


def parse_tsv(tsv: str) -> list[OcrLine]:
    words = []
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        left, top, width, height = (float(c) for c in cols[6:10])
        key = (int(cols[2]), int(cols[3]), int(cols[4]))
        words.append(_Word(cols[11].strip(), (left, top, left + width, top + height), key))
    return _lines(words)


class TesseractOcr:
    name = "tesseract"
    locates = True

    def __init__(self, exe: str | None = None) -> None:
        found = exe or shutil.which("tesseract")
        if not found:
            raise OcrError("Tesseract が見つからないため、OCR できません")
        self.exe = found

    def read(self, png: bytes) -> list[OcrLine]:
        try:
            done = subprocess.run(
                [self.exe, "stdin", "stdout", "-l", OCR_LANGS, "--dpi", str(OCR_DPI), "tsv"],
                input=png,
                capture_output=True,
                timeout=TIMEOUT_SEC,
                check=True,
            )
        except subprocess.TimeoutExpired as e:
            raise OcrError("OCR が時間内に終わりませんでした") from e
        except (OSError, subprocess.CalledProcessError) as e:
            # エラーの出力には原文が入りうるので見せない
            raise OcrError(
                "Tesseract の実行に失敗しました（言語データ jpn・jpn_vert が要ります）"
            ) from e
        return parse_tsv(done.stdout.decode("utf-8", "replace"))


class VisionOcr:
    """Ollama のビジョンモデル。文字の位置は分からないので、マスク済みPDFには使えない。"""

    name = "ollama_vision"
    locates = False

    def __init__(self, config: Config) -> None:
        from kakuremino.ollama_client import RemoteHostError, make_client

        try:
            self.client = make_client(config.ollama, timeout=config.ollama.timeout_sec)
        except RemoteHostError as e:
            raise OcrError(str(e)) from e
        self.model = config.pdf.ocr_vision_model

    def read(self, png: bytes) -> list[OcrLine]:
        try:
            response = self.client.generate(
                model=self.model,
                prompt=VISION_PROMPT,
                images=[base64.b64encode(png).decode()],
                options={"temperature": 0},
            )
        except Exception as e:
            raise OcrError(f"ビジョンモデル {self.model} で読み取れませんでした") from e
        text = response.response or ""
        return [OcrLine(ln.strip()) for ln in text.splitlines() if ln.strip()]


@dataclass(frozen=True)
class OcrChoice:
    """使う OCR エンジン。使わない・使えないときは engine が None（使えない理由は reason）。"""

    engine: OcrEngine | None
    reason: str = ""


def choose(config: Config) -> OcrChoice:
    if not config.pdf.ocr:
        return OcrChoice(None, "設定で OCR を使わないことにしています")
    try:
        if config.pdf.ocr_engine == "ollama_vision":
            return OcrChoice(VisionOcr(config))
        return OcrChoice(TesseractOcr())
    except OcrError as e:
        return OcrChoice(None, str(e))


# 同じページを、読み取りとマスク済みPDFの作成で2回 OCR しないよう、結果をしばらく覚えておく
_CACHE: OrderedDict[tuple[str, str], list[OcrLine]] = OrderedDict()
_CACHE_SIZE = 64
_CACHE_LOCK = threading.Lock()


def read_cached(engine: OcrEngine, png: bytes) -> list[OcrLine]:
    key = (engine.name, hashlib.sha256(png).hexdigest())
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    lines = engine.read(png)
    with _CACHE_LOCK:
        _CACHE[key] = lines
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return lines


_SPACES = re.compile(r"\s+")


def plain(lines: list[OcrLine]) -> str:
    return "\n".join(_SPACES.sub(" ", ln.text).strip() for ln in lines)
