"""画面の部品。"""

import base64
import hashlib
from collections.abc import Callable
from typing import Any

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from kakuremino.models import EntityType, Span
from kakuremino.normalize import word_key
from kakuremino.restore.report import Kind, Segment

# 種別ごとの（背景色, 文字色）
_PERSON = ("#FCE1E4", "#8A2433")
_ORG = ("#DCE9F7", "#1F4E80")
_ADDRESS = ("#DDF0E3", "#1E5E3A")
_NUMBER = ("#FDE7CF", "#8A4B0F")
_CONTACT = ("#ECE3F7", "#5A3A86")
_ID = ("#E8E6E1", "#45423C")

COLORS: dict[EntityType, tuple[str, str]] = {
    EntityType.PERSON: _PERSON,
    EntityType.ORG: _ORG,
    EntityType.PROJECT: _ORG,
    EntityType.ADDRESS: _ADDRESS,
    EntityType.POSTAL: _ADDRESS,
    EntityType.AMOUNT: _NUMBER,
    EntityType.NUMBER: _NUMBER,
    EntityType.DATE: _NUMBER,
    EntityType.PHONE: _CONTACT,
    EntityType.EMAIL: _CONTACT,
    EntityType.URL: _CONTACT,
    EntityType.ID: _ID,
    EntityType.CUSTOM: _ID,
}
LEGEND = {
    "人名": _PERSON,
    "会社・組織・案件": _ORG,
    "住所": _ADDRESS,
    "金額・数字・日付": _NUMBER,
    "連絡先": _CONTACT,
    "ID・そのほか": _ID,
}

_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">
<path d="M20 4 C30 4 35 14 36 34 L4 34 C5 14 10 4 20 4Z" fill="#E8C872" stroke="#B8922F"
 stroke-width="1.5"></path>
<path d="M12 14 L9 34 M17 12 L15 34 M23 12 L25 34 M28 14 L31 34" stroke="#B8922F"
 stroke-width="1.2" fill="none"></path>
<ellipse cx="20" cy="20" rx="8" ry="6" fill="#FFF8E6"></ellipse>
<circle cx="17" cy="20" r="1.4" fill="#2A2824"></circle>
<circle cx="23" cy="20" r="1.4" fill="#2A2824"></circle>
<circle cx="14.5" cy="22.5" r="1.3" fill="#F4A3A8"></circle>
<circle cx="25.5" cy="22.5" r="1.3" fill="#F4A3A8"></circle></svg>"""

# st.html は svg 要素を取り除くため、画像として埋め込む
LOGO = (
    '<img alt="" width="40" height="40" src="data:image/svg+xml;base64,'
    f'{base64.b64encode(_LOGO_SVG.encode()).decode()}">'
)

CSS = """<style>
.block-container{padding-top:1.5rem;max-width:1376px}
.km-header{display:flex;align-items:center;gap:10px}
.km-header b{font-size:20px;letter-spacing:.04em;display:block;line-height:1.3}
.km-header small{font-size:11px;color:#5F5B52}
.km-pill{display:inline-block;padding:4px 14px;border-radius:999px;font-size:12px;
  margin:0 6px 6px 0}
.km-step{background:#FFF;border:1px solid #E4DFD3;color:#5F5B52}
.km-step.now{background:#FBF1D6;border-color:#E8C872;color:#2A2824;font-weight:700}
[class*="st-key-card"]{background:#FFF}
.st-key-found [data-testid="stText"]{font-size:14px;line-height:1.5}
button[data-testid^="stBaseButton"]{border-radius:999px}
</style>"""

_TEXT_CSS = """
.text{font-family:inherit;font-size:15px;line-height:2.1;white-space:pre-wrap;
  overflow-wrap:anywhere;color:#2A2824;max-height:640px;overflow-y:auto;padding:4px}
.text span[role=button]{border-radius:6px;padding:2px 4px;cursor:pointer}
.text .tag{border-radius:6px;padding:2px 4px}
.text .off{border-bottom:2px dashed #C9C2B2;color:#5F5B52;border-radius:0}
.add{position:sticky;bottom:0;display:none;margin-top:8px;padding:10px 18px;border-radius:999px;
  border:1px dashed #B8922F;background:#FBF1D6;color:#6B5214;font:inherit;cursor:pointer;
  max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
"""

# 本文は必ず textContent で入れる（HTML として解釈させない）
_TEXT_JS = """
export default function ({ parentElement, data, setTriggerValue }) {
  const root = parentElement.querySelector(".text")
  const add = parentElement.querySelector(".add")
  root.replaceChildren()
  add.style.display = "none"
  for (const seg of data.segments) {
    const el = document.createElement("span")
    el.textContent = seg.text
    if (seg.cls) el.className = seg.cls
    if (seg.bg) { el.style.background = seg.bg; el.style.color = seg.fg }
    if (seg.title) el.title = seg.title
    if (seg.key) {
      el.setAttribute("role", "button")
      el.setAttribute("aria-pressed", seg.cls === "off" ? "false" : "true")
      el.tabIndex = 0
      const toggle = () => {
        if (String(parentElement.getSelection?.() ?? document.getSelection())) return
        setTriggerValue("toggle", seg.key)
      }
      el.onclick = toggle
      el.onkeydown = (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault()
          setTriggerValue("toggle", seg.key)
        }
      }
    }
    root.append(el)
  }
  if (!data.selectable) return
  let picked = ""
  const onSelect = () => {
    // Shadow DOM の中の選択は、ブラウザによって取り方が違う
    const sel = parentElement.getSelection?.() ?? document.getSelection()
    picked = String(sel ?? "").trim()
    add.style.display = picked ? "block" : "none"
    add.textContent = "＋「" + picked + "」をミノに追加する"
  }
  root.onmouseup = () => setTimeout(onSelect)
  root.onkeyup = () => setTimeout(onSelect)
  // ボタンを押したときに選択が消えないようにする
  add.onmousedown = (e) => e.preventDefault()
  add.onclick = () => {
    if (!picked) return
    setTriggerValue("add", picked)
    ;(parentElement.getSelection?.() ?? document.getSelection())?.removeAllRanges()
    add.style.display = "none"
  }
}
"""

_text_view = st.components.v2.component(
    "kakuremino_text",
    html='<div class="text"></div><button type="button" class="add"></button>',
    css=_TEXT_CSS,
    js=_TEXT_JS,
)


def widget_id(key: str) -> str:
    """ウィジェットのキー。原文がそのままキーにならないようにする。"""
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def review_text(
    text: str,
    spans: list[Span],
    on_toggle: Callable[[str], None],
    on_add: Callable[[str], None],
    *,
    start: int = 0,
    end: int | None = None,
    name: str = "review_text",
) -> None:
    """検出した語に色を付けた本文。クリックで ON/OFF、文字の選択で追加できる。

    start と end を渡すと、本文のその範囲だけを表示する。
    """
    end = len(text) if end is None else end
    segments: list[dict[str, Any]] = []
    # 原文の語をキーとして往復させると 正規化の違いで崩れるので、番号で受け渡す
    keys: list[str] = []
    pos = start
    for s in spans:
        if not start <= s.start < end:
            continue
        segments.append({"text": text[pos : s.start]})
        keys.append(word_key(s.text))
        segment: dict[str, Any] = {"text": text[s.start : min(s.end, end)], "key": str(len(keys))}
        if s.enabled:
            segment["bg"], segment["fg"] = COLORS[s.type]
        else:
            segment |= {"cls": "off", "title": "OFFにした語"}
        segments.append(segment)
        pos = min(s.end, end)
    segments.append({"text": text[pos:end]})

    def toggled() -> None:
        value = st.session_state[name].toggle
        if value and 0 < int(value) <= len(keys):
            on_toggle(keys[int(value) - 1])

    def added() -> None:
        if value := st.session_state[name].add:
            on_add(str(value))

    _text_view(
        data={"segments": segments, "selectable": True},
        key=name,
        on_toggle_change=toggled,
        on_add_change=added,
    )


def restored_text(segments: list[Segment]) -> None:
    """復元後の本文。戻した語と、要確認のトークンに色を付ける。"""
    styles = {
        Kind.PLAIN: {},
        Kind.RESTORED: {"cls": "tag", "bg": "#DDF0E3", "fg": "#1E5E3A"},
        Kind.UNKNOWN: {"cls": "tag", "bg": "#FCE1E4", "fg": "#8A2433"},
    }
    _text_view(
        data={
            "segments": [{"text": s.text, **styles[s.kind]} for s in segments],
            "selectable": False,
        },
        key="restored_text",
        # 使わないが、渡さないと値の初期化で警告が出る
        on_toggle_change=lambda: None,
        on_add_change=lambda: None,
    )


def card(name: str) -> DeltaGenerator:
    """白い背景の枠。name は画面の中で重ならないようにする。"""
    return st.container(border=True, key=f"card_{name}")


def pills(items: dict[str, tuple[str, str]]) -> None:
    st.html(
        "".join(
            f'<span class="km-pill" style="background:{bg};color:{fg}">{label}</span>'
            for label, (bg, fg) in items.items()
        )
    )


def steps(current: int) -> None:
    labels = ["読みこみ", "さがす", "たしかめる", "ミノをかぶせる"]
    st.html(
        "".join(
            f'<span class="km-pill km-step{" now" if i == current else ""}">'
            f"{i} {label}{' ✓' if i < current else ''}</span>"
            for i, label in enumerate(labels, start=1)
        )
    )
