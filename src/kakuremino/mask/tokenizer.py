"""トークンの採番。"""

from collections import Counter

from kakuremino.models import EntityType
from kakuremino.tokens import find_tokens


class Tokenizer:
    """種別ごとに連番のトークンを作る。

    元テキストに最初から書かれているトークン風の文字列とは、番号が重ならないようにする
    （復元のときに取り違えるため）。
    """

    def __init__(self, token_format: str, text: str) -> None:
        self._format = token_format
        self._text = text
        self._reserved = set(find_tokens(text))
        self._counts: Counter[EntityType] = Counter()

    def next(self, type_: EntityType) -> str:
        while True:
            self._counts[type_] += 1
            num = self._counts[type_]
            token = self._format.format(type=type_.value, num=num)
            if (type_.value, num) not in self._reserved and token not in self._text:
                return token
