# カクレミノ（Kakuremino）

資料の秘匿情報に**手元のPCだけで**ミノをかぶせ（マスク）、クラウドAIの回答からミノを脱がせる（復元）デスクトップ向けアプリです。名前の由来は昔話の「隠れ蓑」。

> **PoC・開発中です。** いま使えるのはテキスト（貼り付け・.txt・.md）と PDF（文字を読み取れるもの。出力はマスク済みテキスト）です。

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

## 使いかた

```bash
uv run kakuremino ui       # 画面を起動する（http://127.0.0.1:8501）
```

1. **マスク**：資料を貼り付けるか、ファイル（.txt / .md / .pdf）を読みこんで「かくす言葉をさがす」→ 結果を確かめて「ミノをかぶせる」→ コピーしてクラウドAIへ
2. **対応表をしまう**：合言葉を決めて保存する（忘れると元に戻せません）
3. **復元**：AIの返事を貼り付けて「ミノを脱がせる」

コマンドでも使えます。

```bash
uv run kakuremino mask input.md --out masked.md
uv run kakuremino mask input.pdf --out masked.md   # PDF はテキストにしてマスクする
uv run kakuremino restore reply.md --session <セッションID> --out restored.md
uv run kakuremino sessions list
```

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
- [x] フェーズ1：テキストのマスクと復元
- [x] フェーズ2：UI
- [x] フェーズ3：PDF（テキスト抽出）
- [ ] フェーズ4：Word / Excel / PowerPoint
- [ ] フェーズ5：マスク済みPDFの出力とOCR
- [ ] フェーズ6：仕上げ

## 注意

マスク漏れはゼロにはなりません。クラウドAIに渡す前に、必ず人の目で確認してください。

- PDF の読み順は、複雑なレイアウトでは崩れることがあります。
- スキャンした PDF（文字が画像になっているページ）は、まだ読めません（OCR はフェーズ5で対応予定）。スキャンしたページかどうかの見分けも完全ではありません。
- 行の切れ目で、メールアドレスや電話番号などの語がつながったり分かれたりして、検出から漏れることがあります。
- 図の中の文字や、PDF に添付されたファイルの中身は確かめていません。

テスト用の合成PDFは `uv run python -m tests.fixtures.make_fixtures 出力先` で書き出して確かめられます。

## ライセンス

[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）
