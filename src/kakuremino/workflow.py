"""画面と CLI で共通の手順。"""

from decimal import Decimal

from kakuremino.config import Config
from kakuremino.mask.masker import MaskResult
from kakuremino.models import Session
from kakuremino.store.session import new_session


def make_session(masked: MaskResult, config: Config, source_files: list[str]) -> Session:
    return new_session(
        masked.mappings,
        source_files,
        {
            "model": config.ollama.model,
            "token_format": config.mask.token_format,
            "numbers_mode": config.mask.numbers_mode,
            "scale_factor": str(masked.scale_factor) if masked.scale_factor else None,
        },
    )


def scale_factor(session: Session) -> Decimal | None:
    value = session.settings_snapshot.get("scale_factor")
    return Decimal(str(value)) if value else None
