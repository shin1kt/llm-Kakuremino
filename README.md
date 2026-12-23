# カクレミノ（Kakuremino）

資料の秘匿情報に**手元のPCだけで**ミノをかぶせ（マスク）、クラウドAIの回答からミノを脱がせる（復元）デスクトップ向けアプリです。名前の由来は昔話の「隠れ蓑」。

> **PoC（試作）です。** 使えるのはテキスト（貼り付け・.txt・.md）、PDF（スキャンしたものは OCR で読む。マスク済みテキストと、マスク済みPDFを出力）、Word・Excel・PowerPoint（.docx / .xlsx / .pptx。マスク済みテキストと、書式を保ったマスク済みファイルを出力）です。

- 検出は「辞書・正規表現・ローカルLLM（Ollama）」の3段構え
- 通信先は手元の Ollama だけ
- 復元は対応表による文字列置換（LLMは使わない）

どんなアプリかは、画面つきの [アプリの説明](readme-screenshot.md) を見てください。

設計の詳細は [実装計画書](docs/Kakuremino_実装計画.md)、画面モックは [docs/mockups](docs/mockups) を参照してください。

## セットアップ

入れかたは2つあります。どちらでも、同じ画面が使えます。

- **[Docker で使う](#docker-で使う)**：入れるものは Docker と Ollama だけ。ほかのPCで使いはじめるときは、こちらがかんたんです。
- **uv で入れる**：[1. 必要なものを入れる](#1-必要なものを入れる) から進みます。開発するときや、コマンドで使うことが多いときに向いています。

### 推奨スペック

- 既定のモデル（`qwen3:8b`、8B）なら、VRAM 8GB 以上の GPU、またはメモリ16GB以上の Apple Silicon Mac。
- CPU だけでも動きますが、数十ページの文書で数分〜十数分かかります。
- ディスクは、モデルに約5GB、アプリと依存パッケージに約1GBが必要です。

### Docker で使う

Docker と Ollama だけを入れれば使えます（uv・Python・Tesseract は要りません）。Ollama はコンテナに入れず、ホストのPCで動いているものを使います。

1. [Docker](https://docs.docker.com/get-started/get-docker/)（Compose v2 つき）と [Ollama](https://ollama.com/download) を入れて、起動しておく
   - Linux で Docker Engine を使う場合は、28.0.0 以上にする（`docker version` で確認。古い版では、同じネットワークのほかのPCから画面に届くことがあります）。また、先に下の「[Linux で Docker Engine を使う場合](#linux-で-docker-engine-を使う場合)」の設定をする
2. 次のコマンドを実行する

```bash
git clone https://github.com/shin1kt/llm-Kakuremino.git
cd llm-Kakuremino
ollama pull qwen3:8b       # 検出に使うモデル（約5GB）
docker compose up -d --build
docker compose run --rm app kakuremino doctor   # 動作環境の確認
```

3. ブラウザで http://localhost:8501 を開く（このPCからだけ開けます）

| したいこと | 方法 |
|---|---|
| 起動する（2回目から） | `docker compose up -d` |
| 止める | `docker compose down` |
| 更新する | `git pull` のあと `docker compose up -d --build` |
| ポートを変える | `.env.example` を `.env` にコピーして書きかえ、`docker compose up -d`（既定のままなら `.env` は要りません） |
| 設定を変える | `config.example.toml` を `config.toml` にコピーして編集し、`docker compose cp config.toml app:/home/app/.kakuremino/config.toml` のあと、画面を読みこみなおす。`ollama.host` は既定のままにする |

辞書・対応表・設定は Docker のボリュームに入り、`docker compose down` では消えません。**`docker compose down -v` を実行すると対応表も消え、マスクした資料を元に戻せなくなります。** uv で入れた場合の `~/.kakuremino` とは別のものです。

#### Linux で Docker Engine を使う場合

Ollama の設定が必要です（macOS・Windows では要りません）。Ollama は既定で `127.0.0.1` だけで待ち受けるので、コンテナから届きません。`sudo systemctl edit ollama` で次のように書き、`sudo systemctl restart ollama` を実行してください。

```ini
[Service]
Environment="OLLAMA_HOST=172.17.0.1:11434"
```

- `172.17.0.1` は Docker のブリッジのアドレスです。`ip -4 addr show docker0` で確かめてください。`docker0` が無い場合（Docker Desktop for Linux など）は、この設定をしないでください（Ollama が起動できなくなります）。
- このあと、ホストで `ollama` コマンドを使うときは `OLLAMA_HOST=172.17.0.1:11434 ollama list` のように指定します。
- Ollama が `127.0.0.1` で待ち受けなくなるので、uv で入れたカクレミノからはつながらなくなります。uv で使うときは、この設定を元に戻してください。
- `0.0.0.0` にすると LAN のほかのPCからも Ollama を使えるようになります。その場合は、ファイアウォールで外からの接続を止めてください。
- ufw などのファイアウォールを使っているときは、Docker のネットワークから 11434 番への接続を許可してください。

### 1. 必要なものを入れる

ここからは、uv で入れるときの手順です。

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

Docker で使った場合は、フォルダを消す**前に**、その中で `docker compose down -v --rmi local` を実行します（辞書と対応表も消え、マスクした資料を元に戻せなくなります）。実行しないと、辞書や対応表が Docker のボリュームに残ります。

## 使いかた

画面を起動して、ブラウザで http://localhost:8501 を開きます。

```bash
docker compose up -d       # Docker で使う場合
uv run kakuremino ui       # uv で入れた場合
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

Docker で使う場合は、資料のあるフォルダに移動して、`uv run kakuremino` を次のように置きかえます（`~/llm-Kakuremino` は clone した場所に合わせます）。

```bash
docker compose -f ~/llm-Kakuremino/compose.yaml run --rm -v "${PWD}:/work" -w /work app kakuremino mask input.md --out masked.md
```

- 読み書きできるのは、いまのフォルダの中のファイルだけです。実資料を `llm-Kakuremino` の中に置くときは、まちがってコミットしないよう、git 管理外の `private/` に入れてください。
- 環境変数は `run --rm -e KAKUREMINO_DEBUG=1 …` のように `-e` で渡します。
- Linux で、自分のユーザーIDが1000でないときは、出力先のフォルダに書きこめないことがあります。

思わぬエラーで止まったときは、原文がもれないよう、エラーの種類だけを表示します。詳しい内容が必要なときは、環境変数 `KAKUREMINO_DEBUG=1` を付けてコマンドを実行してください（原文を含むことがあるので、人に見せるときは注意してください）。

## サンプル資料

[samples](samples) に、お試し用の資料があります。会社・人物・連絡先・番号・金額はすべて架空です。

### 短い文書

| ファイル | 形式 | 中身 |
|---|---|---|
| [01_見積もりメール.md](samples/01_見積もりメール.md) | Markdown | 見積りのメール（[アプリの説明](readme-screenshot.md)の画面の例） |
| [02_会議メモ.md](samples/02_会議メモ.md) | Markdown | 定例会議のメモ |
| [03_問い合わせ記録.txt](samples/03_問い合わせ記録.txt) | テキスト | お客様サポートの記録（カード番号・マイナンバーの形の番号を含む） |

### 新商品一式

架空の会社が新商品の社内発表会に向けて作った、という設定の資料一式です。試しかたと見どころは [新商品一式の README](samples/新商品一式/README.md) を見てください。

| ファイル | 形式 | 中身 |
|---|---|---|
| [01_社内発表会_原稿.md](samples/新商品一式/01_社内発表会_原稿.md) | Markdown | 発表の原稿 |
| [01_社内発表会_スライド.pptx](samples/新商品一式/01_社内発表会_スライド.pptx) | PowerPoint | 発表のスライドとノート |
| [02_商品設計図.pdf](samples/新商品一式/02_商品設計図.pdf) | PDF | 組立図・部品表・表題欄 |
| [03_商品社内企画書.docx](samples/新商品一式/03_商品社内企画書.docx) | Word | 企画書（表・ヘッダー・フッター・コメント） |
| [04_取引先データ.xlsx](samples/新商品一式/04_取引先データ.xlsx) | Excel | 卸先・仕入れ先・社内担当の一覧（3シート） |
| [05_見積書_ひだまり架空商事.pdf](samples/新商品一式/05_見積書_ひだまり架空商事.pdf) | PDF | 卸先への見積書 |
| [05_見積書_さくら屋架空百貨店.pdf](samples/新商品一式/05_見積書_さくら屋架空百貨店.pdf) | PDF | 百貨店への見積書 |
| [05_見積書_くらしの架空市場_スキャン.pdf](samples/新商品一式/05_見積書_くらしの架空市場_スキャン.pdf) | PDF（画像） | スキャンした見積書（OCR に Tesseract が必要） |
| [06_材料一覧.xlsx](samples/新商品一式/06_材料一覧.xlsx) | Excel | 部品表と原価の試算（数式つき） |
| [07_仕入れ見積_あおば架空金属.pdf](samples/新商品一式/07_仕入れ見積_あおば架空金属.pdf) | PDF | 仕入れ先からの見積書 |
| [07_仕入れ見積_しらかば架空化成.txt](samples/新商品一式/07_仕入れ見積_しらかば架空化成.txt) | テキスト | 仕入れ先からの見積りのメール |
| [07_仕入れ見積_ふたば架空パッケージ.docx](samples/新商品一式/07_仕入れ見積_ふたば架空パッケージ.docx) | Word | 仕入れ先からの見積書 |
| [辞書の例.csv](samples/新商品一式/辞書の例.csv) | CSV | 「辞書・設定」タブに読みこむ辞書の例 |

「新商品一式」は `uv run python samples/make_product_set.py` で作りなおせます。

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
