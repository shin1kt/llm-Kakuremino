# カクレミノ（Kakuremino）

資料の秘匿情報に**手元のPCだけで**ミノをかぶせ（マスク）、クラウドAIの回答からミノを脱がせる（復元）デスクトップ向けアプリです。名前の由来は昔話の「隠れ蓑」。

> **PoC・開発中です。** 現在はフェーズ0（準備）まで。マスクと復元はまだ使えません。

- 検出は「辞書・正規表現・ローカルLLM（Ollama）」の3段構え
- 通信先は手元の Ollama だけ
- 復元は対応表による文字列置換（LLMは使わない）

設計の詳細は [実装計画書](docs/Kakuremino_実装計画.md)、画面モックは [docs/mockups](docs/mockups) を参照してください。

## セットアップ

必要なもの：[uv](https://docs.astral.sh/uv/)、[Ollama](https://ollama.com/)、Tesseract（スキャンPDFを扱う場合のみ）

```bash
ollama pull qwen3:8b
uv sync
uv run kakuremino doctor   # 動作環境の確認
```

VS Code の Dev Container でも開発できます（Ollama はホスト側で起動してください）。

設定を変えるときは `config.example.toml` を `~/.kakuremino/config.toml` にコピーして編集します。

## 開発

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
```

- テストには合成データだけを使います。**実資料は決してコミットしないでください**（置く場合は git 管理外の `private/` へ）。
- localhost 以外への通信は、テストで自動的に失敗します。

## ロードマップ

- [x] フェーズ0：準備
- [ ] フェーズ1：テキストのマスクと復元
- [ ] フェーズ2：UI
- [ ] フェーズ3：PDF（テキスト抽出）
- [ ] フェーズ4：Word / Excel / PowerPoint
- [ ] フェーズ5：マスク済みPDFの出力とOCR
- [ ] フェーズ6：仕上げ

## 注意

マスク漏れはゼロにはなりません。クラウドAIに渡す前に、必ず人の目で確認してください。

## ライセンス

[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）
