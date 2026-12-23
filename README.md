# カクレミノ（Kakuremino）

資料の秘匿情報に**手元のPCだけで**ミノをかぶせ（マスク）、クラウドAIの回答からミノを脱がせる（復元）デスクトップ向けアプリです。名前の由来は昔話の「隠れ蓑」。

> **PoC（試作）です。** 使えるのはテキスト（貼り付け・.txt・.md）、PDF（スキャンしたものは OCR で読む。マスク済みテキストと、マスク済みPDFを出力）、Word・Excel・PowerPoint（.docx / .xlsx / .pptx。マスク済みテキストと、書式を保ったマスク済みファイルを出力）です。

- 検出は「辞書・正規表現・ローカルLLM（Ollama）」の3段構え
- 通信先は手元の Ollama だけ
- 復元は対応表による文字列置換（LLMは使わない）

どんなアプリかは、画面つきの [アプリの説明](readme-screenshot.md) を見てください。

設計の詳細は [実装計画書](docs/Kakuremino_実装計画.md)、画面モックは [docs/mockups](docs/mockups) を参照してください。

## セットアップ

### 推奨スペック

- 既定のモデル（`qwen3:8b`、8B）なら、VRAM 8GB 以上の GPU、またはメモリ16GB以上の Apple Silicon Mac。
- CPU だけでも動きますが、数十ページの文書で数分〜十数分かかります。
- ディスクは、モデルに約5GB、アプリと依存パッケージに約1GBが必要です。

### 1. 必要なものを入れる

| もの | 用途 | 入れかた |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | Python と依存パッケージの管理（Python 3.11 以上は uv が入れます） | macOS・Linux：`curl -LsSf https://astral.sh/uv/install.sh \| sh`<br>Windows：`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| [Ollama](https://ollama.com/download) | ローカルLLM（検出に使う） | macOS・Windows：公式サイトのインストーラー<br>Linux：`curl -fsSL https://ollama.com/install.sh \| sh` |
| Tesseract と日本語の言語データ（`jpn`・`jpn_vert`） | スキャンPDFの OCR（**スキャンPDFを扱う場合だけ**） | macOS：`brew install tesseract tesseract-lang`<br>Ubuntu・Debian：`sudo apt install tesseract-ocr tesseract-ocr-jpn tesseract-ocr-jpn-vert`<br>Windows：[UB Mannheim 版のインストーラー](https://github.com/UB-Mannheim/tesseract/wiki)で Japanese と Japanese (vertical) を選び、インストール先を PATH に追加 |
| [Git](https://git-scm.com/) | ソースの取得 | 各OSの方法で |

### 2. カクレミノを入れる

```bash
git clone https://github.com/shin1kt/llm-Kakuremino.git
cd llm-Kakuremino
uv sync
ollama pull qwen3:8b       # 検出に使うモデル（約5GB）
uv run kakuremino doctor   # 動作環境の確認
```

`doctor` の結果がすべて `[OK]` なら準備完了です（Tesseract の `[注意]` は、スキャンPDFを扱わなければ問題ありません）。`[NG]` のときは、次を確かめてください。

| 表示 | 対処 |
|---|---|
| Ollama に接続できません | Ollama を起動する（macOS・Windows はアプリを開く、Linux は `ollama serve`） |
| モデル … がありません | 表示されたコマンド（`ollama pull …`）を実行する |
| 対応表の保存先 … に書きこめません | 設定ファイルの `store.session_dir` を、書きこめるフォルダにする |

VS Code の Dev Container でも開発できます（Ollama はホスト側で起動してください）。

### 3. 設定（必要なときだけ）

設定を変えるときは `config.example.toml` を `~/.kakuremino/config.toml` にコピーして編集します（省略した項目は既定値になります）。よく使う項目：

- `ollama.model`：検出に使うモデル。小さいモデルにすると速くなりますが、検出の漏れが増えます。画面の「辞書・設定」タブでも、その画面のあいだだけ変えられます。
- `store.auto_delete_days`：作ってからこの日数がたった対応表を、自動で削除します（既定は0で、自動では削除しません）。
- `pdf.ocr`：スキャンしたページを OCR するか。

### データの置き場所

すべて手元のPCの中にあります。

| 場所 | 中身 |
|---|---|
| `~/.kakuremino/config.toml` | 設定ファイル（作った場合） |
| `~/.kakuremino/dictionary.csv`・`exclude.csv` | ユーザー辞書・除外リスト（画面の「辞書・設定」タブで編集） |
| `~/.kakuremino/sessions/` | 対応表（合言葉で暗号化）。画面の「セッション」タブか `kakuremino sessions` で一覧・削除 |

アンインストールは、`llm-Kakuremino` のフォルダと `~/.kakuremino` を消し、必要なら `ollama rm qwen3:8b` でモデルを消します。

## 使いかた

```bash
uv run kakuremino ui       # 画面を起動する（http://127.0.0.1:8501）
```

1. **マスク**：資料を貼り付けるか、ファイル（.txt / .md / .pdf / .docx / .xlsx / .pptx）を読みこんで「かくす言葉をさがす」→ 結果を確かめて「ミノをかぶせる」→ コピーしてクラウドAIへ（PDF・Office ファイルは、マスク済みファイルもダウンロードできます）
   - ファイルはいくつでも、まとめて読みこめます。ファイルごとに見出し（`## ファイル1：名前`）を付けて1つの文章にし、同じ語にはどのファイルでも同じトークンを付けます。対応表も1つです。マスク済みファイルは、ファイルごとか zip でまとめてダウンロードできます（ファイル名は `masked_1_（マスクした名前）`）。
2. **対応表をしまう**：合言葉を決めて保存する（忘れると元に戻せません）
3. **復元**：AIの返事を貼り付けるか、ファイル（.txt / .md / .docx / .xlsx / .pptx）を読みこんで「ミノを脱がせる」
4. **セッション**：しまってある対応表の一覧・削除

コマンドでも使えます。

```bash
uv run kakuremino mask input.md --out masked.md
uv run kakuremino mask input.pdf --out masked.md --file-out masked.pdf   # マスク済みPDFも出す
uv run kakuremino mask input.docx --out masked.md --file-out masked.docx   # 書式を保ったファイルも出す
uv run kakuremino mask a.docx b.pdf c.md --out masked.md --file-out-dir masked/   # まとめてマスク（対応表は1つ）
uv run kakuremino restore reply.md --session <セッションID> --out restored.md
uv run kakuremino restore reply.xlsx --session <セッションID> --out restored.xlsx
uv run kakuremino sessions list
uv run kakuremino sessions delete <セッションID>
```

思わぬエラーで止まったときは、原文がもれないよう、エラーの種類だけを表示します。詳しい内容が必要なときは、環境変数 `KAKUREMINO_DEBUG=1` を付けてコマンドを実行してください（原文を含むことがあるので、人に見せるときは注意してください）。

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
- [x] フェーズ6：仕上げ

## 注意

マスク漏れはゼロにはなりません。クラウドAIに渡す前に、必ず人の目で確認してください。

- 名前を隠しても、文脈（役職・部署・出来事など）から人や会社を特定できることがあります。
- 数値のモード `scale` で、クラウドAIが計算して新しく作った数値は、自動では元にもどりません。
- Windows では、動作をまだ確かめていません。
- PDF の読み順は、複雑なレイアウトでは崩れることがあります。
- スキャンした PDF（文字が画像になっているページ）は OCR で読みますが、読みまちがいや読み落としがあります。スキャンしたページかどうかの見分けも完全ではありません。
- マスク済みPDFでは、マスクした語の文字を消してトークンを書きこみます。使っている PDF ライブラリ（PyMuPDF）の不具合で、消した語のうしろの文字が少し前に詰まって見えることがあります。
- スキャンしたページのマスク済みPDFは、OCR で見つけた語だけを白く塗った画像のページになります。OCR が読み落とした語は画像に残ります。塗る範囲は、元の語が残らないよう広めにとるので、となりの字まで塗ることがあります。
- スキャンした画像に文字の層を重ねたPDF（スキャナーの「検索できるPDF」など）は、文字の層で読み取ります。マスク済みPDFでは、そのページを OCR し、文字の層と OCR で見つけた語の場所を白く塗った、画像だけのページにします（OCR を使えないときは、マスク済みPDFを作りません）。文字の層の位置がずれていて、OCR も読みまちがえた語は、画像に残ります。そのページの文字は、検索やコピーができなくなります。文字の層を重ねたページかどうかは、ページの大半をおおう画像と、見えない文字（描かない文字や、画像の下にかくれた文字）で見分けます。背景に画像をしいた、ふつうの文字のPDF（文字が見えているもの）は、これまでどおり文字だけを置き換え、画像の文字を確かめるよう知らせます。この見分け方は完全ではなく、検索できるPDFを見落とすと、文字の層だけを置き換えて注意を出します（[#18](https://github.com/shin1kt/llm-Kakuremino/issues/18)・[#20](https://github.com/shin1kt/llm-Kakuremino/issues/20)）。反対に、ふつうの文字のPDFを、文字の層を重ねたページとまちがえることもあります（[#19](https://github.com/shin1kt/llm-Kakuremino/issues/19)・[#21](https://github.com/shin1kt/llm-Kakuremino/issues/21)）。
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
