"""対応表（セッション）の保存・読込。"""

import base64
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from kakuremino.files import write_private
from kakuremino.models import MappingEntry, Session
from kakuremino.store.crypto import decrypt, encrypt

SUFFIX = ".kmino"


class SessionError(Exception):
    """対応表を扱えない。"""


class SessionInfo(BaseModel):
    """合言葉なしで見られる情報。暗号化されないので、秘匿情報を入れないこと。"""

    session_id: str
    created_at: datetime
    count: int
    memo: str = ""


class _File(BaseModel):
    version: int = 1
    info: SessionInfo
    data: str  # base64


def new_session(
    mappings: list[MappingEntry],
    source_files: list[str],
    settings: dict[str, str | float | bool | None],
) -> Session:
    return Session(
        session_id=str(uuid.uuid4()),
        created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        source_files=source_files,
        mappings=mappings,
        settings_snapshot=settings,
    )


class SessionStore:
    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def _path(self, session_id: str) -> Path:
        try:
            # 正規の UUID に直してから使い、フォルダの外を指せないようにする
            return self._dir / f"{uuid.UUID(session_id)}{SUFFIX}"
        except ValueError:
            raise SessionError("セッションIDの形式が正しくありません") from None

    def _read(self, path: Path) -> _File:
        try:
            return _File.model_validate_json(path.read_bytes())
        except FileNotFoundError:
            raise SessionError("対応表が見つかりません") from None
        except (OSError, ValidationError):
            raise SessionError("対応表のファイルを読めません") from None

    @staticmethod
    def _aad(info: SessionInfo) -> bytes:
        return info.model_dump_json().encode()

    def save(self, session: Session, password: str, memo: str = "") -> None:
        if not password:
            raise SessionError("合言葉を入れてください")
        info = SessionInfo(
            session_id=session.session_id,
            created_at=datetime.fromisoformat(session.created_at),
            count=len(session.mappings),
            memo=memo,
        )
        blob = encrypt(session.model_dump_json().encode(), password, self._aad(info))
        file = _File(info=info, data=base64.b64encode(blob).decode())
        write_private(self._path(session.session_id), file.model_dump_json().encode())

    def load(self, session_id: str, password: str) -> Session:
        file = self._read(self._path(session_id))
        try:
            blob = base64.b64decode(file.data, validate=True)
        except ValueError:
            raise SessionError("対応表のファイルを読めません") from None
        return Session.model_validate_json(decrypt(blob, password, self._aad(file.info)))

    def list(self) -> list[SessionInfo]:
        """新しい順の一覧。読めないファイルは飛ばす。"""
        infos = []
        for path in self._dir.glob(f"*{SUFFIX}"):
            try:
                info = self._read(path).info
                if self._path(info.session_id) == path:
                    infos.append(info)
            except SessionError:
                continue
        return sorted(infos, key=lambda i: i.created_at, reverse=True)

    def delete(self, session_id: str) -> None:
        try:
            self._path(session_id).unlink()
        except FileNotFoundError:
            raise SessionError("対応表が見つかりません") from None
