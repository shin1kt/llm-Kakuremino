# カクレミノ（Kakuremino）

資料の秘匿情報に**手元のPCだけで**ミノをかぶせ（マスク）、クラウドAIの回答からミノを脱がせる（復元）デスクトップ向けアプリです。名前の由来は昔話の「隠れ蓑」。

> **PoC・開発中です。** いま使えるのはテキスト（貼り付け・.txt・.md）、PDF（スキャンしたものは OCR で読む。マスク済みテキストと、マスク済みPDFを出力）、Word・Excel・PowerPoint（.docx / .xlsx / .pptx。マスク済みテキストと、書式を保ったマスク済みファイルを出力）です。

- 検出は「辞書・正規表現・ローカルLLM（Ollama）」の3段構え
- 通信先は手元の Ollama だけ
- 復元は対応表による文字列置換（LLMは使わない）

設計の詳細は [実装計画書](docs/Kakuremino_実装計画.md)、画面モックは [docs/mockups](docs/mockups) を参照してください。

## セットアップ

必要なもの：[uv](https://docs.astral.sh/uv/)、[Ollama](https://ollama.com/)、Tesseract と日本語の言語データ `jpn`・`jpn_vert`（スキャンPDFを扱う場合のみ。例：`apt install tesseract-ocr tesseract-ocr-jpn tesseract-ocr-jpn-vert`）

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

1. **マスク**：資料を貼り付けるか、ファイル（.txt / .md / .pdf / .docx / .xlsx / .pptx）を読みこんで「かくす言葉をさがす」→ 結果を確かめて「ミノをかぶせる」→ コピーしてクラウドAIへ（PDF・Office ファイルは、マスク済みファイルもダウンロードできます）
2. **対応表をしまう**：合言葉を決めて保存する（忘れると元に戻せません）
3. **復元**：AIの返事を貼り付けるか、ファイル（.txt / .md / .docx / .xlsx / .pptx）を読みこんで「ミノを脱がせる」

コマンドでも使えます。

```bash
uv run kakuremino mask input.md --out masked.md
uv run kakuremino mask input.pdf --out masked.md --file-out masked.pdf   # マスク済みPDFも出す
uv run kakuremino mask input.docx --out masked.md --file-out masked.docx   # 書式を保ったファイルも出す
uv run kakuremino restore reply.md --session <セッションID> --out restored.md
uv run kakuremino restore reply.xlsx --session <セッションID> --out restored.xlsx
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
- [x] フェーズ4：Word / Excel / PowerPoint
- [x] フェーズ5：マスク済みPDFの出力とOCR
- [ ] フェーズ6：仕上げ

## 注意

マスク漏れはゼロにはなりません。クラウドAIに渡す前に、必ず人の目で確認してください。

- PDF の読み順は、複雑なレイアウトでは崩れることがあります。
- スキャンした PDF（文字が画像になっているページ）は OCR で読みますが、読みまちがいや読み落としがあります。スキャンしたページかどうかの見分けも完全ではありません。
- マスク済みPDFでは、マスクした語の文字を消してトークンを書きこみます。使っている PDF ライブラリ（PyMuPDF）の不具合で、消した語のうしろの文字が少し前に詰まって見えることがあります。
- スキャンしたページのマスク済みPDFは、OCR で見つけた語だけを白く塗った画像のページになります。OCR が読み落とした語は画像に残ります。塗る範囲は、元の語が残らないよう広めにとるので、となりの字まで塗ることがあります。
- スキャンした画像に文字の層を重ねたPDF（スキャナーの「検索できるPDF」など）は、文字の層だけを置き換えます。画像に写った文字は残ることがあるので、マスク済みPDFを開いて確かめてください（[#11](https://github.com/shin1kt/llm-Kakuremino/issues/11)）。
- PDF の復元（AIの返事が PDF の場合）には対応していません。
- 行の切れ目で、メールアドレスや電話番号などの語がつながったり分かれたりして、検出から漏れることがあります。
- 図の中の文字や、PDF に添付されたファイルの中身は確かめていません（マスク済みPDFでは、添付ファイルは消します）。
- Office ファイルの、グラフ・埋め込みファイルの中の文字は確かめていません。
- Word の変更履歴で削除した文字も置き換えますが、変更履歴をすべて承諾してから読みこむと確実です。
- Strict Open XML 形式のファイルと、ほかの文書をはめこんだ Word ファイル（altChunk）、埋め込みファイル（OLE など）のあるファイルのマスク済みファイルは作れません。グラフのデータの埋め込み Excel は、マスク済みファイルから消します。
- Excel の数値のセルは、表示形式（「#,##0円」など）を使わず数値のまま読むため、金額として検出されないことがあります。
- マスク済みの Office ファイルでは、語が段落やセルをまたいでいるときや、置き換えに対応していない場所（Excel の名前の定義の名前など）にあるときは置き換えられません。ファイルの中のすべての文字を調べ、元の語が残っていればファイルを作らずに知らせます。

テスト用の合成ファイルは `uv run python -m tests.fixtures.make_fixtures 出力先`（PDF）、`uv run python -m tests.fixtures.make_office 出力先`（Office）で書き出して確かめられます。

## ライセンス

[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-only）
