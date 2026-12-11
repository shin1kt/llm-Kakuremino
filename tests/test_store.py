import json
from pathlib import Path

import pytest

from kakuremino import log
from kakuremino.models import EntityType, MappingEntry
from kakuremino.store.crypto import WrongPasswordError
from kakuremino.store.session import SUFFIX, SessionError, SessionStore, new_session

MAPPINGS = [MappingEntry(token="[PERSON_001]", original="山田太郎", type=EntityType.PERSON)]


def saved(tmp_path: Path) -> tuple[SessionStore, str, Path]:
    store = SessionStore(tmp_path / "s")
    session = new_session(MAPPINGS, ["極秘.md"], {"scale_factor": None})
    store.save(session, "合言葉", memo="メモ")
    return store, session.session_id, tmp_path / "s" / f"{session.session_id}{SUFFIX}"


def test_roundtrip(tmp_path: Path) -> None:
    store, sid, _ = saved(tmp_path)
    session = store.load(sid, "合言葉")
    assert session.mappings == MAPPINGS
    assert session.source_files == ["極秘.md"]
    (info,) = store.list()
    assert (info.session_id, info.count, info.memo) == (sid, 1, "メモ")


def test_wrong_password(tmp_path: Path) -> None:
    store, sid, _ = saved(tmp_path)
    with pytest.raises(WrongPasswordError):
        store.load(sid, "ちがう")


def test_file_does_not_contain_secrets(tmp_path: Path) -> None:
    _, _, path = saved(tmp_path)
    data = path.read_text(encoding="utf-8")
    assert "山田" not in data
    assert "極秘" not in data
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("field", ["info", "data"])
def test_tampering_is_detected(tmp_path: Path, field: str) -> None:
    store, sid, path = saved(tmp_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if field == "info":
        raw["info"]["memo"] = "改変"
    else:
        raw["data"] = "AAAA" + raw["data"][4:]
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(WrongPasswordError):
        store.load(sid, "合言葉")


def test_broken_file(tmp_path: Path) -> None:
    store, sid, path = saved(tmp_path)
    path.write_text("x", encoding="utf-8")
    assert store.list() == []
    with pytest.raises(SessionError):
        store.load(sid, "合言葉")


def test_delete(tmp_path: Path) -> None:
    store, sid, _ = saved(tmp_path)
    store.delete(sid)
    assert store.list() == []
    with pytest.raises(SessionError):
        store.delete(sid)


@pytest.mark.parametrize("bad", ["../x", "", "/etc/passwd"])
def test_bad_session_id(tmp_path: Path, bad: str) -> None:
    with pytest.raises(SessionError):
        SessionStore(tmp_path).load(bad, "x")


def test_empty_password(tmp_path: Path) -> None:
    with pytest.raises(SessionError):
        SessionStore(tmp_path).save(new_session(MAPPINGS, [], {}), "")


def test_log_rejects_text() -> None:
    with pytest.raises(TypeError):
        log.event("x", text="秘密")  # type: ignore[arg-type]
