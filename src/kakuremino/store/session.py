"""対応表（セッション）の保存・読込。"""

import base64
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ValidationError

from kakuremino import log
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
        return sorted(infos, key=lambda i: _aware(i.created_at), reverse=True)

    def delete(self, session_id: str) -> None:
        try:
            self._path(session_id).unlink()
        except FileNotFoundError:
            raise SessionError("対応表が見つかりません") from None

    def purge(
        self, days: int, now: datetime | None = None, keep: frozenset[str] = frozenset()
    ) -> int:
        """作ってから days 日より古い対応表を消す。消した数を返す。days が0なら消さない。

        日時は暗号化されていない情報（created_at）で判断する。読めないファイルは消さない。
        keep の対応表（いまから使うもの）は、古くても消さない。"""
        if days <= 0:
            return 0
        now = now or datetime.now().astimezone()
        removed = 0
        keep = frozenset(str(uuid.UUID(k)) for k in keep if _is_uuid(k))
        for info in self.list():
            if info.session_id in keep or expires_at(info, days) > now:
                continue
            try:
                self._path(info.session_id).unlink()
            except OSError:  # 消せないファイルは飛ばして、ほかを消す
                continue
            removed += 1
        if removed:
            log.event("sessions_purged", count=removed)
        return removed


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _aware(value: datetime) -> datetime:
    """時差のない日時は、このPCの時差とみなす（並べたり比べたりするときだけ）。

    SessionInfo の値そのものは書きかえない。暗号の検証（AAD）に、保存したときのまま使うため。"""
    return value if value.tzinfo is not None else value.astimezone()


def expires_at(info: SessionInfo, days: int) -> datetime:
    """自動で消える日時。遠い先で日時の範囲をこえるときは、いちばん遠い日時にする。"""
    created = _aware(info.created_at)
    try:
        return created + timedelta(days=days)
    except OverflowError:
        return datetime.max.replace(tzinfo=created.tzinfo)
