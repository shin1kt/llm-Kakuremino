"""ログ出力の窓口。

原文や検出語がログに混ざらないよう、値には数値しか受け付けない。
このパッケージでは logging や print を直接使わず、必ずここを通す。
"""

import logging

_logger = logging.getLogger("kakuremino")


def event(name: str, **meta: int | float) -> None:
    for key, value in meta.items():
        if not isinstance(value, int | float):
            raise TypeError(f"ログに出せるのは数値だけです: {key}")
    _logger.info("%s %s", name, " ".join(f"{k}={v}" for k, v in meta.items()))
