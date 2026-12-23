"""お試し用の大きめのサンプル資料一式を作る（会社・人物・連絡先・金額はすべて架空）。

架空の会社「こもれび架空工房」の新商品の発表に向けた社内資料一式。
テキスト・Markdown・Word・Excel・PowerPoint・PDF（文字のあるもの・スキャンしたもの）が混ざる。

    uv run python samples/make_product_set.py [出力先]   # 既定: samples/新商品一式
"""

import html
import sys
from pathlib import Path

import pymupdf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from pptx import Presentation
from pptx.util import Pt as PptPt

NOTE = "※お試し用の文書です。会社・人物・連絡先・金額はすべて架空です。"

# ---------------------------------------------------------------- 共通のデータ

SELF = {
    "name": "株式会社こもれび架空工房",
    "address": "東京都架空区木漏日町2-8-15 こもれびビル4階",
    "postal": "〒100-0099",
    "phone": "03-5550-1234",
    "fax": "03-5550-1235",
}
PEOPLE = {
    "plan": ("開発部 企画課", "星野 灯", "hoshino.akari@komorebi.example.jp", "内線2041"),
    "design": ("開発部 設計課", "森川 蒼", "morikawa.ao@komorebi.example.jp", "内線2057"),
    "sales": ("営業部 部長", "日向 誠一", "hinata.seiichi@komorebi.example.jp", "090-5550-7781"),
    "buy": ("管理部 購買課", "小春 由衣", "koharu.yui@komorebi.example.jp", "内線3012"),
    "ceo": ("代表取締役", "木下 千尋", "kinoshita@komorebi.example.jp", ""),
}
PRODUCT = {
    "code": "月白（げっぱく）",
    "name": "ぬくもりランチ LUNA",
    "model": "KMB-LN-500",
    "price": 4980,
    "wholesale": 2890,
    "cost": 1742,
    "release": "2027年3月1日",
    "announce": "2027年1月15日",
    "first_lot": 20000,
}
# 卸先・販売先（未発表）
CUSTOMERS = [
    {
        "name": "株式会社ひだまり架空商事",
        "kind": "卸",
        "address": "大阪府架空市陽だまり3-1-7",
        "person": "大空 翔太",
        "dept": "生活雑貨部 課長",
        "phone": "06-5550-2468",
        "email": "ohzora.shota@hidamari.example.com",
        "rate": "58%",
        "credit": 30_000_000,
        "account": "架空銀行 梅田支店 普通 4821937",
    },
    {
        "name": "さくら屋架空百貨店 本店",
        "kind": "小売",
        "address": "東京都架空区桜通1-1-1",
        "person": "春野 さくら",
        "dept": "家庭用品売場 バイヤー",
        "phone": "03-5550-8642",
        "email": "haruno.sakura@sakuraya.example.co.jp",
        "rate": "64%",
        "credit": 8_000_000,
        "account": "架空信用金庫 本店営業部 当座 0071526",
    },
    {
        "name": "株式会社ゆうなぎ架空ネット",
        "store": "くらしの架空市場",
        "kind": "EC",
        "address": "福岡県架空市夕凪5-9-2",
        "person": "夏目 凪",
        "dept": "EC事業部 マーチャンダイザー",
        "phone": "092-555-0137",
        "email": "natsume.nagi@yuunagi.example.net",
        "rate": "60%",
        "credit": 15_000_000,
        "account": "架空銀行 博多支店 普通 6630184",
    },
]
# 仕入れ先
SUPPLIERS = [
    {
        "name": "有限会社あおば架空金属",
        "item": "外容器・内容器（SUS304）、真空断熱加工",
        "address": "新潟県架空市青葉町4-2",
        "person": "鉄田 剛",
        "phone": "0256-55-0101",
        "email": "tetsuda@aoba-metal.example.jp",
    },
    {
        "name": "株式会社しらかば架空化成",
        "item": "蓋本体・中皿（PP樹脂）",
        "address": "埼玉県架空市白樺台1-18",
        "person": "白樺 理沙",
        "phone": "048-555-0202",
        "email": "shirakaba.risa@shirakaba-kasei.example.jp",
    },
    {
        "name": "みずなら架空ゴム工業株式会社",
        "item": "シリコーンパッキン",
        "address": "愛知県架空市水楢町7-3",
        "person": "水楢 健",
        "phone": "052-555-0303",
        "email": "mizunara@mizunara-gomu.example.jp",
    },
    {
        "name": "たけのこ架空竹材店",
        "item": "竹の天板",
        "address": "鹿児島県架空市竹之子2-5",
        "person": "竹野 一郎",
        "phone": "0995-55-0404",
        "email": "takeno@takenoko-chikuzai.example.jp",
    },
    {
        "name": "株式会社ふたば架空パッケージ",
        "item": "化粧箱・取扱説明書",
        "address": "東京都架空区双葉3-3-9",
        "person": "双葉 結",
        "phone": "03-5550-0505",
        "email": "futaba.yui@futaba-pkg.example.jp",
    },
]
# 部品表（BOM）：（部品, 材料, 仕様, 数, 単価, 仕入れ先の番号）
BOM = [
    ("外容器", "SUS304", "板厚0.5mm 深絞り", 1, 420, 0),
    ("内容器", "SUS304", "板厚0.4mm 電解研磨", 1, 360, 0),
    ("真空断熱加工", "-", "外容器と内容器の溶接・真空引き", 1, 280, 0),
    ("蓋本体", "PP樹脂", "食品衛生法適合 乳白色", 1, 95, 1),
    ("中皿", "PP樹脂", "300ml 仕切り付き", 1, 48, 1),
    ("パッキン", "シリコーン", "耐熱120℃", 2, 22, 2),
    ("天板", "孟宗竹", "厚さ5mm ウレタン塗装", 1, 180, 3),
    ("化粧箱", "紙（コートボール）", "4色印刷 取扱説明書を含む", 1, 120, 4),
    ("組立費", "-", "自社工場（架空第二工場）", 1, 150, None),
    ("検査・梱包", "-", "全数検査", 1, 45, None),
]


def full_name(c: dict) -> str:
    """取引先の名前（店の名前があれば、かっこで付ける）。"""
    return f"{c['name']}（{c['store']}）" if c.get("store") else c["name"]


def yen(n: int) -> str:
    return f"{n:,}円"


def bom_cost() -> int:
    return sum(q * u for _, _, _, q, u, _ in BOM)


assert bom_cost() == PRODUCT["cost"]

# ---------------------------------------------------------------- プレゼン原稿

SLIDES = [
    (
        "新商品のご紹介：ぬくもりランチ LUNA",
        ["開発コード「月白」", "社内発表会 2026年12月18日", "開発部 企画課 星野 灯"],
        "みなさん、こんにちは。開発部 企画課の星野 灯です。本日は、来年3月に発売を予定している"
        "新商品、開発コード「月白」、商品名「ぬくもりランチ LUNA」についてご紹介します。"
        "この内容は、2027年1月15日の社外発表まで社外秘です。取引先の名前も含めて、社外には"
        "決して話さないでください。",
    ),
    (
        "開発の背景",
        [
            "在宅勤務と出社の組み合わせが定着",
            "「温かいお弁当を職場で」の声が多い",
            "既存品は重い・洗いにくい",
        ],
        "開発のきっかけは、昨年のお客様アンケートです。回答 3,412件のうち、約4割の方が"
        "「お昼に温かいものを食べたい」と答えました。いっぽうで、いまの保温弁当箱は重くて"
        "洗いにくい、という不満も多く寄せられました。",
    ),
    (
        "商品の概要",
        [
            f"型番 {PRODUCT['model']}：真空断熱のランチボックス",
            "容量 500ml＋中皿300ml、6時間後も60℃以上",
            "竹の天板で、見た目も手ざわりもやわらかく",
        ],
        "LUNA は、ステンレスの真空断熱の容器に、竹の天板をのせたランチボックスです。"
        "朝に入れたごはんが、お昼でも60℃以上を保ちます。重さは従来品より約30%軽い、"
        "410グラムです。設計は設計課の森川 蒼さんが担当しました。",
    ),
    (
        "価格と原価",
        [
            f"希望小売価格 {yen(PRODUCT['price'])}（税抜）",
            f"卸値 {yen(PRODUCT['wholesale'])}、原価 {yen(PRODUCT['cost'])}",
            "粗利率は卸値に対して約39.7%",
        ],
        f"希望小売価格は税抜 {yen(PRODUCT['price'])} です。卸値は {yen(PRODUCT['wholesale'])}、"
        f"原価は1個あたり {yen(PRODUCT['cost'])} を見こんでいます。いちばん大きいのは"
        "ステンレスの容器で、有限会社あおば架空金属さんにお願いしています。"
        "原価の内訳は、配布した材料一覧をご覧ください。",
    ),
    (
        "販路（未発表）",
        [
            "卸：株式会社ひだまり架空商事（5,000個）",
            "百貨店：さくら屋架空百貨店 本店（1,200個）",
            "EC：くらしの架空市場（3,000個）",
        ],
        "初回の販路は3つです。卸は株式会社ひだまり架空商事の大空 翔太さん、百貨店は"
        "さくら屋架空百貨店のバイヤーの春野 さくらさん、ECは株式会社ゆうなぎ架空ネットが"
        "運営する「くらしの架空市場」の夏目 凪さんと話を進めています。どの取引先も、"
        "まだ公表していません。",
    ),
    (
        "スケジュール",
        [
            "12月：金型の発注",
            "2027年1月15日：社外発表",
            f"2027年3月1日：発売（初回 {PRODUCT['first_lot']:,}個）",
        ],
        "金型は今月中に発注します。1月15日に社外発表、3月1日に発売です。"
        f"初回の生産は {PRODUCT['first_lot']:,}個を予定しています。営業部の日向 誠一部長の"
        "もとで、各社への見積書はすでにお送りしました。",
    ),
    (
        "まとめ",
        [
            "温かさと軽さを両立した新しいランチボックス",
            "1月15日の発表までは社外秘",
            "質問は星野まで（内線2041）",
        ],
        "以上です。くりかえしになりますが、1月15日の発表までは社外秘です。ご質問は、"
        "企画課の星野までお願いします。メールは hoshino.akari@komorebi.example.jp です。",
    ),
]


def presentation_md() -> str:
    lines = [NOTE, "", "# 社内発表会 原稿：新商品「ぬくもりランチ LUNA」", ""]
    lines += ["発表者：開発部 企画課 星野 灯 ／ 2026年12月18日 ／ **社外秘**", ""]
    for i, (title, bullets, script) in enumerate(SLIDES, start=1):
        lines += [f"## スライド{i}：{title}", ""]
        lines += [f"- {b}" for b in bullets]
        lines += ["", f"> {script}", ""]
    return "\n".join(lines)


def presentation_pptx(path: Path) -> None:
    prs = Presentation()
    for i, (title, bullets, script) in enumerate(SLIDES):
        layout = prs.slide_layouts[0 if i == 0 else 1]
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = title
        body = slide.placeholders[1].text_frame
        body.text = bullets[0]
        for b in bullets[1:]:
            body.add_paragraph().text = b
        for p in body.paragraphs:
            for r in p.runs:
                r.font.size = PptPt(22 if i else 20)
        slide.notes_slide.notes_text_frame.text = script
    prs.core_properties.author = "星野 灯"
    prs.core_properties.title = "新商品 社内発表会（社外秘）"
    prs.save(str(path))


# ---------------------------------------------------------------- 社内企画書（Word）


def planning_docx(path: Path) -> None:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.size = Pt(10.5)
    section = doc.sections[0]
    section.header.paragraphs[0].text = f"社外秘　{SELF['name']}"
    section.footer.paragraphs[0].text = "作成：開発部 企画課 星野 灯 ／ 承認：営業部長 日向 誠一"
    p = doc.add_paragraph(NOTE)
    p.runs[0].font.size = Pt(8)
    doc.add_heading(f"新商品企画書：{PRODUCT['name']}（開発コード {PRODUCT['code']}）", 0)
    doc.add_paragraph("2026年11月28日　開発部 企画課 星野 灯").alignment = WD_ALIGN_PARAGRAPH.RIGHT

    doc.add_heading("1. 背景と目的", 1)
    intro = doc.add_paragraph(
        "在宅勤務と出社を組み合わせる働き方が定着し、職場で温かい昼食をとりたいという声が"
        "増えている。昨年のお客様アンケート（回答3,412件）では、約4割が「温かいお弁当」を"
        "望んでいる。いっぽう既存の保温弁当箱には「重い」「洗いにくい」という不満が多い。"
    )
    doc.add_paragraph(
        "本企画では、軽くて洗いやすい真空断熱のランチボックスを開発し、30代〜40代の働く人に届ける。"
    )

    doc.add_heading("2. 商品の概要", 1)
    spec = [
        ("商品名", PRODUCT["name"]),
        ("開発コード", PRODUCT["code"]),
        ("型番", PRODUCT["model"]),
        ("容量", "本体500ml＋中皿300ml"),
        ("保温性能", "6時間後も60℃以上（室温20℃）"),
        ("重さ", "410g（従来品比 約30%軽量）"),
        ("主な材料", "SUS304（真空断熱）、PP樹脂、シリコーン、孟宗竹"),
        ("設計担当", "開発部 設計課 森川 蒼"),
    ]
    table = doc.add_table(rows=0, cols=2)
    table.style = "Light Grid Accent 1"
    for k, v in spec:
        row = table.add_row().cells
        row[0].text, row[1].text = k, v

    doc.add_heading("3. 価格の設定", 1)
    price = doc.add_table(rows=1, cols=3)
    price.style = "Light Grid Accent 1"
    for cell, text in zip(price.rows[0].cells, ["項目", "金額（税抜）", "備考"], strict=True):
        cell.text = text
    margin = PRODUCT["wholesale"] - PRODUCT["cost"]
    for row in [
        ("希望小売価格", yen(PRODUCT["price"]), "競合品A社 5,500円、B社 4,200円"),
        ("卸値", yen(PRODUCT["wholesale"]), "掛率 約58%"),
        ("原価", yen(PRODUCT["cost"]), "材料一覧（06_材料一覧.xlsx）による"),
        ("粗利（1個）", yen(margin), f"粗利率 {margin / PRODUCT['wholesale']:.1%}"),
    ]:
        cells = price.add_row().cells
        for cell, text in zip(cells, row, strict=True):
            cell.text = text

    doc.add_heading("4. 販路（未発表・取扱注意）", 1)
    for c, qty in zip(CUSTOMERS, [5000, 1200, 3000], strict=True):
        doc.add_paragraph(
            f"{full_name(c)}・{c['kind']}：初回 {qty:,}個、担当 {c['person']} 様",
            style="List Bullet",
        )
    doc.add_paragraph("いずれも2027年1月15日の社外発表まで、社名を公表しない約束である。")

    doc.add_heading("5. スケジュール", 1)
    sched = doc.add_table(rows=1, cols=2)
    sched.style = "Light Grid Accent 1"
    sched.rows[0].cells[0].text, sched.rows[0].cells[1].text = "時期", "内容"
    for when, what in [
        ("2026年12月", "金型の発注（あおば架空金属・しらかば架空化成）"),
        ("2027年1月15日", "社外発表"),
        ("2027年2月", "初回生産 20,000個"),
        (PRODUCT["release"], "発売"),
    ]:
        cells = sched.add_row().cells
        cells[0].text, cells[1].text = when, what

    doc.add_heading("6. リスク", 1)
    for text in [
        "ステンレスの価格の上昇（あおば架空金属から、来年4月以降の値上げの打診あり）",
        "竹の天板の供給量（たけのこ架空竹材店の生産能力は月8,000枚まで）",
        "発表前の情報漏れ（取引先名・価格は社外秘）",
    ]:
        doc.add_paragraph(text, style="List Bullet")
    doc.add_comment(
        intro.runs,
        text="アンケートの元データは管理部にあります。日向",
        author="日向 誠一",
        initials="日",
    )
    doc.core_properties.author = "星野 灯"
    doc.core_properties.comments = "社外秘：新商品 月白"
    doc.save(str(path))


# ---------------------------------------------------------------- 取引先データ・材料一覧（Excel）

HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="2F6B4F")


def _header(ws, row: list[str], widths: list[int]) -> None:
    ws.append(row)
    for i, cell in enumerate(ws[ws.max_row], start=1):
        cell.font, cell.fill = HEAD, HEAD_FILL
        cell.alignment = Alignment(horizontal="center")
        ws.column_dimensions[cell.column_letter].width = widths[i - 1]


def partners_xlsx(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "卸先・販売先"
    ws.append([NOTE])
    _header(
        ws,
        [
            "取引先",
            "種別",
            "住所",
            "担当者",
            "部署・役職",
            "電話",
            "メール",
            "掛率",
            "与信限度額",
            "振込先",
        ],
        [34, 6, 28, 12, 22, 14, 34, 6, 14, 32],
    )
    for c in CUSTOMERS:
        ws.append(
            [
                full_name(c),
                c["kind"],
                c["address"],
                c["person"],
                c["dept"],
                c["phone"],
                c["email"],
                c["rate"],
                c["credit"],
                c["account"],
            ]
        )
        ws.cell(ws.max_row, 9).number_format = '#,##0"円"'
    ws["A3"].comment = Comment("年間契約の更新は3月。大空さんは4月に部長に昇進予定", "日向 誠一")

    ws2 = wb.create_sheet("仕入れ先")
    ws2.append([NOTE])
    _header(ws2, ["仕入れ先", "品目", "住所", "担当者", "電話", "メール"], [30, 34, 26, 12, 14, 40])
    for s in SUPPLIERS:
        ws2.append([s["name"], s["item"], s["address"], s["person"], s["phone"], s["email"]])

    ws3 = wb.create_sheet("社内担当")
    ws3.append([NOTE])
    _header(ws3, ["役割", "部署", "氏名", "メール", "連絡先"], [12, 18, 12, 38, 16])
    for role, (dept, name, email, tel) in zip(
        ["企画", "設計", "営業", "購買", "承認"], PEOPLE.values(), strict=True
    ):
        ws3.append([role, dept, name, email, tel])
    wb.properties.creator = "小春 由衣"
    wb.save(path)


def materials_xlsx(path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "部品表"
    ws.append([NOTE])
    ws.append(
        [f"{PRODUCT['name']}（{PRODUCT['model']}）部品表・原価　作成：管理部 購買課 小春 由衣"]
    )
    _header(
        ws,
        ["部品", "材料", "仕様", "数量", "単価", "金額", "仕入れ先"],
        [14, 18, 30, 6, 10, 10, 30],
    )
    first = ws.max_row + 1
    for part, material, spec, qty, unit, sup in BOM:
        r = ws.max_row + 1
        supplier = SUPPLIERS[sup]["name"] if sup is not None else SELF["name"]
        ws.append([part, material, spec, qty, unit, f"=D{r}*E{r}", supplier])
        ws.cell(r, 5).number_format = ws.cell(r, 6).number_format = '#,##0"円"'
    last = ws.max_row
    ws.append(["合計（1個あたりの原価）", "", "", "", "", f"=SUM(F{first}:F{last})", ""])
    ws.cell(ws.max_row, 6).number_format = '#,##0"円"'
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    total = f"F{ws.max_row}"

    ws2 = wb.create_sheet("原価試算")
    ws2.append([NOTE])
    ws2.column_dimensions["A"].width = 26
    ws2.column_dimensions["B"].width = 16
    rows = [
        ("希望小売価格（税抜）", PRODUCT["price"]),
        ("卸値", PRODUCT["wholesale"]),
        ("原価（部品表より）", f"=部品表!{total}"),
        ("1個あたりの粗利", "=B3-B4"),
        ("粗利率", "=B5/B3"),
        ("初回生産数", PRODUCT["first_lot"]),
        ("初回の粗利の合計", "=B5*B7"),
    ]
    for label, value in rows:
        ws2.append([label, value])
    for r in (2, 3, 4, 5, 8):
        ws2.cell(r, 2).number_format = '#,##0"円"'
    ws2.cell(6, 2).number_format = "0.0%"
    ws2.cell(7, 2).number_format = '#,##0"個"'
    ws2["A4"].comment = Comment("あおば架空金属の値上げ（4月〜）が通ると +38円", "小春 由衣")
    wb.properties.creator = "小春 由衣"
    wb.save(path)


# ---------------------------------------------------------------- PDF


def _text(page: pymupdf.Page, x: float, y: float, text: str, size: float = 10.5) -> None:
    """(x, y) を文字の下の線にして書く。

    insert_text の組み込みの日本語フォントは、英数字を全角の幅で並べてしまう（OCR で
    「9 , 9 9 9」のように読まれる）ので、英数字を普通の幅で並べる HTML の書きかたを使う。"""
    rect = pymupdf.Rect(x, y - size * 1.3, page.rect.width - 4, y + size * 0.6)
    css = f"* {{font-family: sans-serif; font-size: {size}px; margin: 0; white-space: nowrap;}}"
    spare, _ = page.insert_htmlbox(rect, html.escape(text), css=css, scale_low=1)
    if spare < 0:
        raise ValueError(f"文字が収まりません: {text}")


def _save(doc: pymupdf.Document, path: Path) -> None:
    doc.subset_fonts()  # 使った文字だけをうめこむ（ファイルを小さくする）
    path.write_bytes(doc.tobytes(garbage=4, deflate=True))


def _table(
    page: pymupdf.Page,
    x: float,
    y: float,
    widths: list[float],
    rows: list[list[str]],
    height: float = 20,
    size: float = 9.5,
) -> float:
    for i, row in enumerate(rows):
        cx = x
        for w, value in zip(widths, row, strict=True):
            rect = pymupdf.Rect(cx, y + i * height, cx + w, y + (i + 1) * height)
            fill = (0.9, 0.94, 0.91) if i == 0 else None
            page.draw_rect(rect, color=(0.3, 0.3, 0.3), fill=fill, width=0.6)
            _text(page, rect.x0 + 4, rect.y1 - 6, value, size)
            cx += w
    return y + len(rows) * height


def _quote_page(
    doc: pymupdf.Document,
    number: str,
    date: str,
    to: str,
    to_person: str,
    sender: dict[str, str],
    sender_person: str,
    items: list[tuple[str, int, int]],
    remarks: list[str],
) -> None:
    page = doc.new_page(width=595, height=842)
    _text(page, 40, 30, NOTE, 7.5)
    _text(page, 250, 70, "御 見 積 書", 20)
    _text(page, 400, 100, f"見積番号　{number}", 9.5)
    _text(page, 400, 114, f"発行日　　{date}", 9.5)
    _text(page, 50, 140, f"{to}　御中", 13)
    _text(page, 50, 158, f"{to_person} 様", 11)
    page.draw_line((50, 164), (300, 164), width=0.8)
    y = 120
    for line in [
        sender["name"],
        sender.get("postal", ""),
        sender["address"],
        f"TEL {sender['phone']}",
        f"担当：{sender_person}",
    ]:
        _text(page, 360, y + 30, line.strip(), 9.5)
        y += 14
    subtotal = sum(q * u for _, q, u in items)
    tax = subtotal // 10
    _text(page, 50, 210, "下記のとおり、お見積り申し上げます。", 10.5)
    _text(page, 50, 238, f"御見積金額　{yen(subtotal + tax)}（税込）", 15)
    page.draw_line((50, 244), (330, 244), width=1.2)
    rows = [["品名", "数量", "単価", "金額"]]
    rows += [[name, f"{q:,}", yen(u), yen(q * u)] for name, q, u in items]
    rows += [
        ["小計", "", "", yen(subtotal)],
        ["消費税（10%）", "", "", yen(tax)],
        ["合計", "", "", yen(subtotal + tax)],
    ]
    y = _table(page, 50, 270, [205, 75, 100, 125], rows)
    _text(page, 50, y + 30, "備考", 10.5)
    for i, r in enumerate(remarks):
        _text(page, 60, y + 50 + i * 16, f"・{r}", 9.5)


def customer_quotes(out: Path) -> None:
    me = {**SELF}
    sales = f"営業部 {PEOPLE['sales'][1]}"
    quotes = [
        (
            CUSTOMERS[0],
            "KM-2026-1201",
            [
                (f"{PRODUCT['name']}（{PRODUCT['model']}）", 5000, PRODUCT["wholesale"]),
                ("店頭用什器（専用）", 50, 8000),
            ],
            [
                "納期：2027年2月20日（貴社 架空市物流センター着）",
                "お支払い：月末締め翌月末払い",
                "本見積の内容は、2027年1月15日の社外発表まで秘密としてお取り扱いください",
            ],
        ),
        (
            CUSTOMERS[1],
            "KM-2026-1202",
            [
                (f"{PRODUCT['name']}（{PRODUCT['model']}）", 1200, 3190),
                ("店頭デモンストレーション（3日間）", 1, 150000),
            ],
            [
                "納期：2027年2月25日",
                "デモ要員は弊社 企画課 星野 灯が手配します",
                "有効期限：2027年1月31日",
            ],
        ),
        (
            CUSTOMERS[2],
            "KM-2026-1203",
            [
                (f"{PRODUCT['name']}（{PRODUCT['model']}）", 3000, 2990),
                ("配送料（一式）", 1, 120000),
            ],
            [
                "納期：2027年2月27日（分納可）",
                "商品画像・説明文は1月15日以降にご提供します",
                "有効期限：2027年1月31日",
            ],
        ),
    ]
    names = ["ひだまり架空商事", "さくら屋架空百貨店", "くらしの架空市場"]
    for (c, number, items, remarks), short in zip(quotes, names, strict=True):
        doc = pymupdf.open()
        _quote_page(
            doc, number, "2026年12月10日", c["name"], c["person"], me, sales, items, remarks
        )
        doc.set_metadata({"author": PEOPLE["sales"][1], "title": f"見積書 {number}"})
        if short == "くらしの架空市場":
            _save(
                _scanned(doc), out / f"05_見積書_{short}_スキャン.pdf"
            )  # 紙に印刷してスキャンしたもの
        else:
            _save(doc, out / f"05_見積書_{short}.pdf")


def _scanned(doc: pymupdf.Document) -> pymupdf.Document:
    """ページを画像にして、文字のない（スキャンしたような）PDFにする。"""
    out = pymupdf.open()
    for page in doc:
        pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
        new = out.new_page(width=page.rect.width, height=page.rect.height)
        new.insert_image(new.rect, stream=pix.tobytes("jpeg", jpg_quality=85))
    return out


def supplier_quote_pdf(path: Path) -> None:
    s = SUPPLIERS[0]
    doc = pymupdf.open()
    items = [
        ("外容器 SUS304 板厚0.5mm", 20000, 420),
        ("内容器 SUS304 板厚0.4mm", 20000, 360),
        ("真空断熱加工", 20000, 280),
        ("金型費（外容器・内容器）", 1, 1800000),
    ]
    _quote_page(
        doc,
        "AOB-26-0457",
        "2026年12月3日",
        SELF["name"],
        f"管理部 購買課 {PEOPLE['buy'][1]}",
        {**s, "postal": "〒950-0099"},
        s["person"],
        items,
        [
            "納期：金型 発注後45日、量産品 2027年2月10日から分納",
            "2027年4月以降は、材料費の改定により単価を見直す場合があります",
            "支払条件：金型費は発注時に50%、残りは初回納品時",
        ],
    )
    doc.set_metadata({"author": s["person"], "title": "御見積書 AOB-26-0457"})
    _save(doc, path)


def drawing_pdf(path: Path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)  # A4 横
    gray = (0.25, 0.25, 0.25)
    page.draw_rect(pymupdf.Rect(20, 20, 822, 575), color=gray, width=1.2)
    _text(page, 30, 36, NOTE, 7.5)

    def dim(
        p0: tuple[float, float], p1: tuple[float, float], label: str, offset: tuple[float, float]
    ) -> None:
        a = (p0[0] + offset[0], p0[1] + offset[1])
        b = (p1[0] + offset[0], p1[1] + offset[1])
        page.draw_line(p0, a, color=gray, width=0.4)
        page.draw_line(p1, b, color=gray, width=0.4)
        page.draw_line(a, b, color=gray, width=0.6)
        _text(page, (a[0] + b[0]) / 2 - 14, (a[1] + b[1]) / 2 - 3, label, 8.5)

    # 正面図
    _text(page, 80, 80, "正面図", 10)
    page.draw_rect(pymupdf.Rect(80, 150, 330, 280), color=gray, width=1)  # 本体
    page.draw_rect(pymupdf.Rect(74, 130, 336, 150), color=gray, width=1)  # 蓋
    page.draw_rect(
        pymupdf.Rect(90, 124, 320, 130), color=gray, fill=(0.85, 0.78, 0.6), width=0.6
    )  # 竹天板
    page.draw_line((80, 165), (330, 165), color=gray, width=0.4, dashes="[3] 0")  # 内容器
    dim((80, 280), (330, 280), "190", (0, 24))
    dim((330, 124), (330, 280), "95", (30, 0))
    # 上面図
    _text(page, 420, 80, "上面図", 10)
    page.draw_rect(pymupdf.Rect(420, 110, 670, 255), color=gray, width=1, radius=0.12)
    page.draw_rect(
        pymupdf.Rect(440, 125, 650, 240), color=gray, width=0.5, radius=0.1, dashes="[3] 0"
    )
    dim((420, 255), (670, 255), "190", (0, 24))
    dim((670, 110), (670, 255), "110", (30, 0))
    # 引き出し線と部品番号
    for n, (x, y), (tx, ty) in [
        ("①", (200, 270), (150, 330)),
        ("②", (200, 172), (250, 330)),
        ("③", (300, 140), (360, 110)),
        ("④", (85, 150), (40, 110)),
        ("⑤", (200, 126), (200, 100)),
    ]:
        page.draw_line((x, y), (tx, ty), color=gray, width=0.4)
        _text(page, tx - 4, ty + (12 if ty > y else -2), n, 10)

    # 部品表
    rows = [["番号", "部品", "材料", "仕様", "仕入れ先"]]
    for n, (part, material, spec, _, _, sup) in zip(
        "①②③④⑤", [BOM[0], BOM[1], BOM[3], BOM[5], BOM[6]], strict=True
    ):
        rows.append([n, part, material, spec, SUPPLIERS[sup]["name"] if sup is not None else ""])
    _table(page, 40, 360, [30, 60, 70, 150, 140], rows, height=18, size=8.5)
    _text(page, 40, 485, "注記：1. 内面は電解研磨（Ra0.4以下）　2. 食品衛生法に適合すること", 8.5)
    _text(page, 40, 500, "　　　3. 6時間後60℃以上（室温20℃）", 8.5)

    # 表題欄
    title = [
        ["品名", f"{PRODUCT['name']}（開発コード {PRODUCT['code']}）"],
        ["図番", f"{PRODUCT['model']}-A01　尺度 1:2　単位 mm"],
        ["設計", f"{PEOPLE['design'][1]}　2026/11/20"],
        ["検図", f"{PEOPLE['plan'][1]}　2026/11/22"],
        ["承認", f"{PEOPLE['sales'][1]}　2026/11/25"],
        ["会社", SELF["name"]],
    ]
    _table(page, 510, 440, [40, 270], title, height=20, size=8.5)
    _text(page, 510, 432, "社外秘", 11)
    doc.set_metadata(
        {"author": PEOPLE["design"][1], "title": f"{PRODUCT['model']} 組立図", "subject": "社外秘"}
    )
    _save(doc, path)


# ---------------------------------------------------------------- テキスト・Word の仕入れ見積


def supplier_mail_txt() -> str:
    s = SUPPLIERS[1]
    lines = [
        NOTE,
        "",
        f"差出人: {s['person']} <{s['email']}>",
        f"宛先: {PEOPLE['buy'][1]} <{PEOPLE['buy'][2]}>",
        f"CC: {PEOPLE['design'][1]} <{PEOPLE['design'][2]}>",
        "日時: 2026年12月5日 16:42",
        "件名: Re: 蓋・中皿のお見積り（月白）",
        "",
        f"{SELF['name']}",
        f"{PEOPLE['buy'][0]} {PEOPLE['buy'][1]} 様",
        "",
        f"いつもお世話になっております。{s['name']}の{s['person']}です。",
        "先日ご依頼いただいた、新しいランチボックス（開発コード 月白）の蓋と中皿について、",
        "下記のとおりお見積りいたします。",
        "",
        "　蓋本体（PP、乳白色）　20,000個 × 95円 = 1,900,000円",
        "　中皿（PP、300ml）　　20,000個 × 48円 =   960,000円",
        "　金型費（2型）　　　　一式　　　　　　=   650,000円",
        "　――――――――――――――――――――――――",
        "　小計 3,510,000円（税抜）",
        "",
        "金型は、図面（KMB-LN-500-A01）を受領してから30日で仕上がります。",
        "森川さんの図面で、蓋のツメの形を少し変えると、単価を3円下げられそうです。",
        "来週、弊社の工場（埼玉県架空市白樺台1-18）でご相談できればと思います。",
        "",
        "--",
        f"{s['name']} 営業課",
        f"{s['person']}",
        f"TEL {s['phone']} / {s['email']}",
    ]
    return "\n".join(lines) + "\n"


def package_quote_docx(path: Path) -> None:
    s = SUPPLIERS[4]
    doc = Document()
    doc.add_paragraph(NOTE).runs[0].font.size = Pt(8)
    doc.add_heading("御見積書", 0).alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph("見積番号 FTB-1129　2026年12月8日").alignment = WD_ALIGN_PARAGRAPH.RIGHT
    doc.add_paragraph(f"{SELF['name']} 御中\n管理部 購買課 {PEOPLE['buy'][1]} 様")
    doc.add_paragraph(
        f"{s['name']}\n{s['address']}\nTEL {s['phone']}\n担当：{s['person']}"
    ).alignment = WD_ALIGN_PARAGRAPH.RIGHT
    items = [
        ("化粧箱（4色印刷・窓なし）", 20000, 98),
        ("取扱説明書（A5・8ページ）", 20000, 22),
        ("版代・デザインデータ作成", 1, 180000),
    ]
    table = doc.add_table(rows=1, cols=4)
    table.style = "Light Grid Accent 1"
    for cell, text in zip(table.rows[0].cells, ["品名", "数量", "単価", "金額"], strict=True):
        cell.text = text
    subtotal = 0
    for name, q, u in items:
        cells = table.add_row().cells
        for cell, text in zip(cells, [name, f"{q:,}", yen(u), yen(q * u)], strict=True):
            cell.text = text
        subtotal += q * u
    for label, value in [
        ("小計", subtotal),
        ("消費税（10%）", subtotal // 10),
        ("合計", subtotal + subtotal // 10),
    ]:
        cells = table.add_row().cells
        cells[0].text, cells[3].text = label, yen(value)
    doc.add_paragraph("")
    doc.add_paragraph(
        f"箱の表面に「{PRODUCT['name']}」のロゴを入れます。ロゴのデータは1月15日の発表前にいただけますと幸いです。"
    )
    doc.add_paragraph("納期：校了後20営業日")
    section = doc.sections[0]
    section.footer.paragraphs[0].text = f"{s['name']}　担当 {s['person']}　{s['email']}"
    doc.core_properties.author = s["person"]
    doc.save(str(path))


# ---------------------------------------------------------------- 説明と辞書

README = f"""{NOTE}

# サンプル資料一式：こもれび架空工房の新商品「{PRODUCT["name"]}」

架空の会社「{SELF["name"]}」が、新商品（開発コード {PRODUCT["code"]}）の社内発表会に向けて
作った資料一式です。商品名・価格・原価・未発表の取引先・担当者の名前と連絡先などが、
いろいろな形式のファイルに散らばっています。カクレミノで読みこんで、マスクと復元を試せます。

| ファイル | 形式 | 中身 | 試せること |
|---|---|---|---|
| 01_社内発表会_原稿.md | Markdown | 発表の原稿（スライドごと） | まずはこれ。名前・会社・金額・メール |
| 01_社内発表会_スライド.pptx | PowerPoint | 同じ内容のスライドとノート | マスク済みの .pptx を作る |
| 02_商品設計図.pdf | PDF | 組立図・部品表・表題欄 | 図面の中の名前、マスク済みPDF |
| 03_商品社内企画書.docx | Word | 企画書（表・ヘッダー・フッター・コメント） | マスク済みの .docx を作る |
| 04_取引先データ.xlsx | Excel | 卸先・仕入れ先・社内担当の一覧（3シート） | セルの一覧、口座番号、コメント |
| 05_見積書_ひだまり架空商事.pdf | PDF | 自社から卸先への見積書 | マスク済みPDF |
| 05_見積書_さくら屋架空百貨店.pdf | PDF | 自社から百貨店への見積書 | マスク済みPDF |
| 05_見積書_くらしの架空市場_スキャン.pdf | PDF（画像） | 印刷してスキャンした見積書 | OCR（Tesseract が必要） |
| 06_材料一覧.xlsx | Excel | 部品表と原価の試算（数式つき） | 数値のセル、数式 |
| 07_仕入れ見積_あおば架空金属.pdf | PDF | 仕入れ先からの見積書 | マスク済みPDF |
| 07_仕入れ見積_しらかば架空化成.txt | テキスト | 見積りのメール | メールの署名・CC |
| 07_仕入れ見積_ふたば架空パッケージ.docx | Word | 仕入れ先からの見積書 | マスク済みの .docx を作る |
| 辞書の例.csv | CSV | 開発コード・商品名など、LLM が見落としやすい語 | 「辞書・設定」タブに読みこむ |

## 試しかた

```bash
uv run kakuremino ui
```

「マスク」タブでファイルを読みこみ、「かくす言葉をさがす」→「ミノをかぶせる」。
開発コード「月白」や商品名「LUNA」は、ふつうの言葉なので LLM が見落としがちです。
`辞書の例.csv` の語を「辞書・設定」タブの辞書に入れると、確実にマスクできます。

コマンドでは、たとえば次のようにします。

```bash
uv run kakuremino mask samples/新商品一式/03_商品社内企画書.docx --out masked.md --file-out masked.docx
```

## 見どころ（うまくいかないところも含めて）

- **人の名前**は、LLM（Ollama）で見つけます。`--no-llm` や、Ollama につながらないときは、
  辞書と正規表現で見つかる語（メール・電話・金額・郵便番号・辞書の語）だけがマスクされます。
- **スキャンした見積書**（05_…_スキャン.pdf）は、OCR の限界を見るのにも使えます。
  - 「9,999,000円」が「9.999.000円」と読まれるなど、OCR の読みまちがいで金額や社名が
    見つからず、マスク済みPDFの画像に残ることがあります。
  - 塗る範囲を広めにとるので、となりの字（「小計」など）まで塗られることがあります。
  - マスク済みPDFは、必ず開いて目で確かめてください。
- **表のセル**から読んだ文字は、セルの境目をまたぐ語も見つけられるよう、表のあとに
  本文としてもう一度出ることがあります（読み取りの仕様）。

この一式は `uv run python samples/make_product_set.py` で作りなおせます。
"""

DICTIONARY = [
    ("月白", "PROJECT"),
    ("げっぱく", "PROJECT"),
    ("ぬくもりランチ LUNA", "PROJECT"),
    ("LUNA", "PROJECT"),
    ("KMB-LN-500", "ID"),
    ("こもれび架空工房", "ORG"),
    ("くらしの架空市場", "ORG"),
    ("架空第二工場", "ORG"),
]


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("新商品一式")
    out.mkdir(parents=True, exist_ok=True)
    (out / "README.md").write_text(README, encoding="utf-8")
    (out / "01_社内発表会_原稿.md").write_text(presentation_md(), encoding="utf-8")
    presentation_pptx(out / "01_社内発表会_スライド.pptx")
    drawing_pdf(out / "02_商品設計図.pdf")
    planning_docx(out / "03_商品社内企画書.docx")
    partners_xlsx(out / "04_取引先データ.xlsx")
    customer_quotes(out)
    materials_xlsx(out / "06_材料一覧.xlsx")
    supplier_quote_pdf(out / "07_仕入れ見積_あおば架空金属.pdf")
    (out / "07_仕入れ見積_しらかば架空化成.txt").write_text(supplier_mail_txt(), encoding="utf-8")
    package_quote_docx(out / "07_仕入れ見積_ふたば架空パッケージ.docx")
    csv = "".join(f"{w},{t}\n" for w, t in DICTIONARY)
    (out / "辞書の例.csv").write_text(csv, encoding="utf-8-sig")
    for p in sorted(out.iterdir()):
        print(f"{p.stat().st_size:>8,}  {p.name}")


if __name__ == "__main__":
    main()
