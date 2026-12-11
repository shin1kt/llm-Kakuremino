import json
from itertools import pairwise
from pathlib import Path
from typing import Any

import httpx
import ollama
import pytest

from kakuremino.config import Config, OllamaConfig
from kakuremino.detect import detect_all
from kakuremino.detect.dictionary import (
    load_dictionary,
    load_excludes,
    parse_dictionary,
    save_dictionary,
    save_excludes,
)
from kakuremino.detect.llm import LLMUnavailableError, detect_llm, load_prompt, split_chunks
from kakuremino.detect.merge import merge
from kakuremino.models import EntityType as T
from kakuremino.models import Source, Span
from kakuremino.review import review

ALL = set(T)


def reply(*entities: tuple[str, str]) -> str:
    return json.dumps({"entities": [{"text": x, "type": t} for x, t in entities]})


class FakeChat:
    """決めておいた返事を順に返す LLM。最後の返事は繰り返す。"""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.calls = 0

    def __call__(self, system: str, text: str, schema: dict[str, Any], attempt: int) -> str:
        r = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        if isinstance(r, Exception):
            raise r
        return r


def span(text: str, start: int, end: int, source: Source, type_: T = T.ORG) -> Span:
    return Span(start=start, end=end, text=text[start:end], type=type_, source=source)


# --- チャンク分割


@pytest.mark.parametrize("text", ["あ" * 5000, "段落\n\n" * 800, "文。" * 3000, "短い", "x" * 1500])
def test_chunks_cover_text_with_overlap(text: str) -> None:
    chunks = split_chunks(text, 1500, 200)
    assert chunks[0][0] == 0
    assert chunks[-1][1] == len(text)
    assert all(e - s <= 1500 for s, e in chunks)
    assert all(a[1] - b[0] == 200 for a, b in pairwise(chunks))


def test_no_chunks_for_blank() -> None:
    assert split_chunks(" \n", 1500, 200) == []


# --- LLM


def test_llm_positions_and_honorific() -> None:
    chat = FakeChat(reply(("山田太郎様", "PERSON"), ("ｻｸﾗ商事", "ORG")))
    text = "サクラ商事の山田太郎様"
    spans = detect_llm(text, Config(), ALL, chat=chat).spans
    assert {(s.text, s.type) for s in spans} == {("山田太郎", T.PERSON), ("サクラ商事", T.ORG)}


def test_llm_hallucination_and_disabled_types_are_dropped() -> None:
    chat = FakeChat(reply(("いない人", "PERSON"), ("2024年", "DATE"), ("x", "BAD")))
    assert detect_llm("2024年のx", Config(), {T.PERSON}, chat=chat).spans == []


def test_llm_retries_bad_json() -> None:
    chat = FakeChat("{", httpx.ReadTimeout("x"), reply(("山田", "PERSON")))
    result = detect_llm("山田", Config(), ALL, chat=chat)
    assert (chat.calls, len(result.spans), result.failed_chunks) == (3, 1, 0)


def test_llm_gives_up_after_retries() -> None:
    chat = FakeChat("{")
    result = detect_llm("山田", Config(), ALL, chat=chat)
    assert (chat.calls, result.failed_chunks, result.unavailable) == (3, 1, None)


def test_llm_server_error_is_retried() -> None:
    chat = FakeChat(ollama.ResponseError("x", 500), reply())
    assert detect_llm("山田", Config(), ALL, chat=chat).failed_chunks == 0


def test_llm_unavailable_is_reported() -> None:
    result = detect_llm("山田", Config(), ALL, chat=FakeChat(LLMUnavailableError("だめ")))
    assert result.unavailable == "だめ"


def test_llm_refuses_remote_host() -> None:
    config = Config(ollama=OllamaConfig(host="http://192.0.2.1:11434"))
    assert "192.0.2.1" in (detect_llm("山田", config, ALL).unavailable or "")


def test_llm_progress() -> None:
    seen: list[tuple[int, int]] = []
    detect_llm("あ" * 4000, Config(), ALL, lambda d, t: seen.append((d, t)), FakeChat(reply()))
    assert seen == [(i, len(seen)) for i in range(1, len(seen) + 1)]


def test_builtin_prompt_is_packaged() -> None:
    assert "抽出器" in load_prompt("")


def test_missing_prompt_file_is_reported() -> None:
    config = Config()
    config.detect.prompt_file = "/nonexistent.txt"
    assert detect_llm("山田", config, ALL, chat=FakeChat(reply())).unavailable


# --- 統合


def test_every_occurrence_is_found() -> None:
    chat = FakeChat(reply(("山田", "PERSON")), reply())
    text = "山田。" + "あ" * 3000 + "山田。"
    result = detect_all(text, Config(), chat=chat)
    assert [s.start for s in merge(result.spans, text)] == [0, 3003]


def test_dictionary_and_excludes() -> None:
    chat = FakeChat(reply(("わが社", "ORG")))
    text = "くじらとわが社"
    result = detect_all(text, Config(), [("くじら", T.PROJECT)], ["わが社"], chat=chat)
    assert {s.text for s in result.spans} == {"くじら"}


def test_warning_when_llm_fails() -> None:
    assert detect_all("山田", Config(), chat=FakeChat(LLMUnavailableError("だめ"))).warnings
    assert detect_all("山田", Config(), chat=FakeChat("{")).warnings
    assert not detect_all("山田", Config(), use_llm=False).warnings


# --- 辞書


def test_dictionary_csv_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "d.csv"
    words = [("株式会社,サクラ", T.ORG), ('引用"符', T.CUSTOM)]
    save_dictionary(path, words)
    assert load_dictionary(path) == words
    assert path.stat().st_mode & 0o777 == 0o600
    save_excludes(path, ["東京"])
    assert load_excludes(path) == ["東京"]
    assert load_dictionary(tmp_path / "none.csv") == []


def test_dictionary_csv_variants() -> None:
    data = "語句,種別\nサクラ,会社・組織\nくじら,project\nななし\n\n".encode("cp932")
    assert parse_dictionary(data) == [
        ("サクラ", T.ORG),
        ("くじら", T.PROJECT),
        ("ななし", T.CUSTOM),
    ]


# --- 重なりの解消


def test_merge_drops_contained() -> None:
    t = "東京都港区芝1-2-3"
    spans = [span(t, 3, 5, Source.DICTIONARY), span(t, 0, 11, Source.LLM, T.ADDRESS)]
    assert [(s.start, s.end, s.type) for s in merge(spans, t)] == [(0, 11, T.ADDRESS)]


def test_merge_unions_partial_overlap_with_higher_priority_type() -> None:
    t = "0123456789"
    merged = merge([span(t, 0, 6, Source.LLM, T.ORG), span(t, 4, 8, Source.REGEX, T.ID)], t)
    assert [(s.start, s.end, s.text, s.type) for s in merged] == [(0, 8, "01234567", T.ID)]


def test_merge_same_range_uses_priority() -> None:
    t = "abc"
    merged = merge([span(t, 0, 3, x, T.ORG if x is Source.MANUAL else T.ID) for x in Source], t)
    assert [(s.source, s.type) for s in merged] == [(Source.MANUAL, T.ORG)]


def test_merge_keeps_adjacent() -> None:
    t = "abcd"
    spans = [span(t, 0, 2, Source.LLM), span(t, 2, 4, Source.LLM)]
    assert merge(spans, t) == spans


# --- レビュー


def test_review_off_and_on_again() -> None:
    t = "株式会社サクラ"
    spans = [span(t, 0, 7, Source.LLM), span(t, 4, 7, Source.DICTIONARY)]
    assert [s.text for s in review(t, spans, set()).spans] == [t]

    off = review(t, spans, {t})
    # 隠れていた短い語が現れ、OFF にした語も一覧に残って元に戻せる
    assert [(s.text, s.enabled) for s in off.spans] == [("サクラ", True)]
    assert {(c.text, c.enabled) for c in off.candidates} == {(t, False), ("サクラ", True)}


def test_review_off_union() -> None:
    t = "0123456789"
    spans = [span(t, 0, 6, Source.LLM), span(t, 4, 8, Source.REGEX)]
    off = review(t, spans, {"01234567"})
    assert [(s.text, s.enabled) for s in off.spans] == [("01234567", False)]
    assert [(c.text, c.count, c.enabled) for c in off.candidates] == [("01234567", 1, False)]


def test_exclude_and_off_ignore_whitespace() -> None:
    text = "みどり商事とみどり 商事"
    chat = FakeChat(reply(("みどり商事", "ORG")))
    assert detect_all(text, Config(), excludes=["みどり商事"], chat=chat).spans == []

    spans = detect_all(text, Config(), chat=chat).spans
    assert review(text, spans, set()).enabled_count == 1
    assert review(text, spans, {"みどり商事"}).enabled_count == 0
