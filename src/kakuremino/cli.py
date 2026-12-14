"""CLI エントリポイント。"""

import json
import os
import subprocess
from decimal import Decimal
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from pydantic import ValidationError

from kakuremino import workflow
from kakuremino.bundle import (
    Part,
    combine,
    download_name,
    masked_name,
    spread,
    without_headings,
)
from kakuremino.config import Config, ConfigError, MaskConfig, load_config
from kakuremino.detect import detect_all
from kakuremino.detect.dictionary import load_dictionary, load_excludes
from kakuremino.doctor import Status, run_checks
from kakuremino.files import DecodeError, decode_text, write_private
from kakuremino.formats import (
    FILE_SUFFIXES,
    OFFICE_SUFFIXES,
    PDF_SUFFIXES,
    SUFFIXES,
    TEXT_SUFFIXES,
    can_mask_file,
    is_office,
    mask_file,
    read_document,
)
from kakuremino.formats.base import ExtractedDoc, FormatError
from kakuremino.formats.pdf.ocr import OcrChoice, choose
from kakuremino.mask.masker import instruction, mask_text, maskable
from kakuremino.models import SOURCE_LABELS, TYPE_LABELS
from kakuremino.normalize import word_key
from kakuremino.restore.restorer import restore_text
from kakuremino.review import Review, review
from kakuremino.store.crypto import WrongPasswordError
from kakuremino.store.session import SessionError, SessionStore
from kakuremino.verify.leak_check import find_leaks

# 例外時にローカル変数（原文を含みうる）を画面に出さない
app = typer.Typer(
    help="カクレミノ：秘匿情報にミノをかぶせるツール",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
sessions_app = typer.Typer(help="保存した対応表を管理する。", no_args_is_help=True)
app.add_typer(sessions_app, name="sessions")

_COLORS = {
    Status.OK: typer.colors.GREEN,
    Status.WARN: typer.colors.YELLOW,
    Status.NG: typer.colors.RED,
}

ConfigOption = Annotated[
    Path | None,
    typer.Option("--config", help="設定ファイル（既定: ~/.kakuremino/config.toml）"),
]
PassEnvOption = Annotated[
    str | None, typer.Option(help="合言葉を入れた環境変数の名前（省略すると入力を求める）")
]


def _fail(message: str, code: int = 1) -> NoReturn:
    typer.echo(message, err=True)
    raise typer.Exit(code)


def _load_config(path: Path | None) -> Config:
    try:
        return load_config(path)
    except ConfigError as e:
        _fail(str(e), 2)


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as e:
        _fail(f"ファイルを読めません: {path.name}（{e.strerror}）", 2)


def _read_text(path: Path) -> str:
    if path.suffix.lower() not in TEXT_SUFFIXES:
        readable = sorted(TEXT_SUFFIXES | OFFICE_SUFFIXES)
        _fail(f"読めるのは {', '.join(readable)} だけです: {path.name}", 2)
    try:
        return decode_text(path.read_bytes())
    except (OSError, DecodeError) as e:
        _fail(f"ファイルを読めません: {path.name}（{e}）", 2)


def _ocr(path: Path, cfg: Config) -> OcrChoice | None:
    """PDF のスキャンしたページに使う OCR。PDF でなければ None。"""
    return choose(cfg) if path.suffix.lower() in PDF_SUFFIXES else None


def _read_document(
    path: Path, data: bytes, cfg: Config, ocr: OcrChoice | None = None
) -> ExtractedDoc:
    if path.suffix.lower() not in SUFFIXES:
        _fail(f"読めるのは {', '.join(sorted(SUFFIXES))} だけです: {path.name}", 2)
    try:
        return read_document(path.name, data, cfg.pdf, ocr)
    except FormatError as e:
        _fail(f"ファイルを読めません: {path.name}（{e}）", 2)


def _write(path: Path, data: bytes) -> None:
    try:
        write_private(path, data)
    except OSError as e:
        _fail(f"書き込めません: {path}（{e.strerror}）", 2)


def _store(cfg: Config, keep: str | None = None) -> SessionStore:
    """対応表の保存先。設定の日数より古い対応表は、ここで消す（keep の対応表は消さない）。

    消せなくても、マスク・復元は止めない。"""
    store = SessionStore(cfg.store.session_dir)
    try:
        removed = store.purge(cfg.store.auto_delete_days, keep=frozenset([keep] if keep else []))
    except Exception:
        typer.secho("注意: 古い対応表を消せませんでした", fg=typer.colors.YELLOW, err=True)
    else:
        if removed:
            days = cfg.store.auto_delete_days
            typer.echo(f"{days}日より前の対応表を{removed}件、自動で削除しました", err=True)
    return store


def _password(env: str | None, confirm: bool) -> str:
    if env:
        value = os.environ.get(env, "")
        if not value:
            _fail(f"環境変数 {env} に合言葉が入っていません", 2)
        return value
    return str(typer.prompt("合言葉", hide_input=True, confirmation_prompt=confirm))


@app.callback()
def main() -> None:
    pass


def run() -> None:
    """コマンドの入り口。思わぬエラーでは、原文を含みうる詳しい内容を出さずに止まる。

    環境変数 KAKUREMINO_DEBUG=1 のときは、詳しい内容（トレースバック）を出す。"""
    try:
        app()
    except Exception as e:
        if os.environ.get("KAKUREMINO_DEBUG") == "1":
            raise
        typer.secho(
            f"思わぬエラーで止まりました（{type(e).__name__}）。"
            "もう一度ためしても直らないときは、KAKUREMINO_DEBUG=1 を付けて実行すると、"
            "詳しい内容が出ます（原文を含むことがあるので、人に見せるときは注意してください）。",
            fg=typer.colors.RED,
            err=True,
        )
        raise SystemExit(1) from None


@app.command()
def doctor(config: ConfigOption = None) -> None:
    """動作環境（Ollama・モデル・Tesseract）を確認する。"""
    checks = run_checks(_load_config(config))
    for c in checks:
        label = typer.style(f"[{c.status.value}]", fg=_COLORS[c.status])
        typer.echo(f"{label} {c.name}: {c.detail}")
    if any(c.status is Status.NG for c in checks):
        raise typer.Exit(1)


@app.command()
def ui(
    config: ConfigOption = None,
    port: Annotated[int, typer.Option(help="ポート番号")] = 8501,
) -> None:
    """画面（ブラウザ）を起動する。"""
    from kakuremino.ui.launch import command

    _load_config(config)  # 設定の間違いは起動前に知らせる
    try:
        raise typer.Exit(subprocess.run(command(config, port)).returncode)
    except KeyboardInterrupt:
        raise typer.Exit(0) from None


def _dump(result: Review) -> bytes:
    rows = [
        {
            "text": c.text,
            "type": c.type.value,
            "source": c.source.value,
            "count": c.count,
            "enabled": c.enabled,
        }
        for c in result.candidates
    ]
    return json.dumps(rows, ensure_ascii=False, indent=2).encode() + b"\n"


def _read_disabled(path: Path) -> set[str]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        return {word_key(r["text"]) for r in rows if r["enabled"] is False}
    except (OSError, ValueError, KeyError, TypeError):
        _fail(f"検出結果のファイルを読めません: {path}", 2)


@app.command()
def mask(
    input_files: Annotated[
        list[Path],
        typer.Argument(
            metavar="INPUT...",
            help="元の資料（.txt / .md / .pdf / .docx / .xlsx / .pptx）。いくつでも。"
            "複数なら、同じ語にはどのファイルでも同じトークンを付け、対応表を1つにする",
        ),
    ],
    out: Annotated[Path, typer.Option(help="マスク済みテキストの出力先")],
    file_out: Annotated[
        Path | None,
        typer.Option(
            "--file-out",
            "--pdf-out",
            help="マスク済みファイル（.pdf / .docx / .xlsx / .pptx。入力と同じ形式）の出力先。"
            "資料が1つのときだけ",
        ),
    ] = None,
    file_out_dir: Annotated[
        Path | None,
        typer.Option(
            "--file-out-dir",
            help="マスク済みファイル（PDF・Office の資料ごと）を書き出すフォルダ。"
            "ファイル名は masked_1_（マスクした名前） になる",
        ),
    ] = None,
    dump_detections: Annotated[
        Path | None, typer.Option(help="検出結果（JSON）の出力先。原文の語句を含む")
    ] = None,
    session_pass_env: PassEnvOption = None,
    model: Annotated[str | None, typer.Option(help="使うモデル")] = None,
    numbers: Annotated[
        str | None, typer.Option(help="数字のあつかい（token / scale / magnitude / keep）")
    ] = None,
    no_llm: Annotated[bool, typer.Option("--no-llm", help="LLMを使わずにさがす")] = False,
    yes: Annotated[bool, typer.Option("--yes", help="検出結果の確認を省略する")] = False,
    config: ConfigOption = None,
) -> None:
    """資料の秘匿情報にミノをかぶせる。"""
    cfg = _load_config(config)
    if model:
        cfg.ollama.model = model
    if numbers:
        try:
            cfg.mask = MaskConfig.model_validate({**cfg.mask.model_dump(), "numbers_mode": numbers})
        except ValidationError:
            _fail("--numbers は token / scale / magnitude / keep のどれかです", 2)
    if file_out and file_out_dir:
        _fail("--file-out と --file-out-dir は、どちらか1つにしてください", 2)
    if file_out and len(input_files) > 1:
        _fail("資料が複数のときは、--file-out ではなく --file-out-dir を使ってください", 2)
    if file_out and (
        not can_mask_file(input_files[0].name)
        or file_out.suffix.lower() != input_files[0].suffix.lower()
    ):
        listed = " / ".join(sorted(FILE_SUFFIXES))
        _fail(f"--file-out は、{listed} の資料と同じ形式で指定してください", 2)
    if file_out_dir and not any(can_mask_file(p.name) for p in input_files):
        listed = " / ".join(sorted(FILE_SUFFIXES))
        _fail(f"--file-out-dir は、{listed} の資料があるときに使ってください", 2)
    paths = [p.resolve() for p in (*input_files, out, dump_detections, file_out) if p]
    if len(set(paths)) < len(paths):
        _fail("同じファイルが2回指定されているか、出力先がほかのファイルと同じです", 2)
    parts, ocrs = [], []
    for path in input_files:
        data = _read_bytes(path)
        ocrs.append(_ocr(path, cfg))
        doc = _read_document(path, data, cfg, ocrs[-1])
        parts.append(Part(path.name, doc, data if can_mask_file(path.name) else None))
    combined = combine(parts)
    text = combined.text
    for notice in combined.notices:
        typer.secho(f"注意: {notice}", fg=typer.colors.YELLOW, err=True)
    password = _password(session_pass_env, confirm=True)

    try:
        dictionary = load_dictionary(cfg.detect.dictionary_csv)
        excludes = load_excludes(cfg.detect.exclude_csv)
    except (OSError, DecodeError) as e:
        _fail(f"辞書を読めません（{e}）", 2)
    detection = detect_all(
        text,
        cfg,
        dictionary,
        excludes,
        use_llm=not no_llm,
        progress=lambda done, total: typer.echo(f"さがしています… {done}/{total}", err=True),
    )
    for warning in detection.warnings:
        typer.secho(f"注意: {warning}", fg=typer.colors.RED, err=True)
    if detection.warnings and yes:
        _fail("検出が不完全なため中止しました。--yes を外すか、--no-llm を付けてください")

    spans = maskable(spread(text, detection.spans, combined.locked), cfg.mask)
    result = review(text, spans, set())
    for c in result.candidates:
        typer.echo(
            f"  {TYPE_LABELS[c.type]}\t{c.text!r}\t{SOURCE_LABELS[c.source]}\t{c.count}か所",
            err=True,
        )
    if dump_detections:
        _write(dump_detections, _dump(result))
    if not yes:
        review_file = dump_detections or out.with_name(out.name + ".detections.json")
        try:
            _write(review_file, _dump(result))
            typer.echo(
                f"\n検出結果を {review_file} に書き出しました（原文の語句を含みます）。\n"
                '見落としがないか確かめてください。マスクしない語は "enabled" を false にして'
                "保存してから進んでください。",
                err=True,
            )
            proceed = typer.confirm("ミノをかぶせますか？", err=True)
            disabled = _read_disabled(review_file) if proceed else set()
        finally:
            # 原文の語句が入っているので、中断されたときも残さない
            if dump_detections is None:
                review_file.unlink(missing_ok=True)
        if not proceed:
            _fail("中止しました")
        result = review(text, spans, disabled)

    masked = mask_text(text, result.spans, cfg.mask)
    checked = without_headings(masked.text) if combined.locked else masked.text
    if leaks := find_leaks(checked, masked.mappings):
        tokens = "、".join(m.token for m in leaks)
        _fail(f"もれチェックに失敗しました。元の語が本文に残っています: {tokens}")
    files: list[tuple[Path, bytes]] = []
    if file_out or file_out_dir:
        for number, part in enumerate(parts, start=1):
            if part.data is None:
                continue
            suffix = Path(part.name).suffix.lower()
            if file_out:
                target = file_out
            else:
                assert file_out_dir is not None
                name = masked_name(part.name, masked.mappings)
                many = len(parts) > 1
                target = file_out_dir / (
                    download_name(number, name, suffix) if many else f"masked{suffix}"
                )
            try:
                made = mask_file(
                    part.name, part.data, masked.mappings, cfg.pdf, ocrs[number - 1], part.doc.text
                )
            except FormatError as e:
                _fail(f"マスク済みファイルを作れませんでした: {part.name}（{e}）")
            for notice in made.notices:
                label = f"{part.name}：" if len(parts) > 1 else ""
                typer.secho(f"注意: {label}{notice}", fg=typer.colors.YELLOW, err=True)
            files.append((target, made.data))

    # 書き出す前に、入力やほかの出力を上書きしないか確かめる
    targets = [t.resolve() for t, _ in files]
    others = {p.resolve() for p in (*input_files, out, dump_detections) if p}
    if len(set(targets)) < len(targets) or set(targets) & others:
        _fail("マスク済みファイルの出力先が、入力やほかの出力と同じです", 2)

    # 対応表がないと元に戻せないので、先に保存する
    session = workflow.make_session(masked, cfg, [p.name for p in parts])
    store = _store(cfg)
    try:
        store.save(session, password)
    except (OSError, SessionError):
        _fail("対応表を保存できませんでした")
    header = instruction(cfg.mask) if cfg.mask.add_instruction_header else ""
    _write(out, (header + masked.text).encode())
    typer.echo(f"{len(masked.mappings)}種類の語にミノをかぶせました: {out}")
    for target, data in files:
        _write(target, data)
        typer.echo(f"マスク済みファイル: {target}")
    typer.echo(f"セッションID: {session.session_id}")


@app.command()
def restore(
    input_file: Annotated[
        Path,
        typer.Argument(metavar="INPUT", help="AIの返事（.txt / .md / .docx / .xlsx / .pptx）"),
    ],
    session: Annotated[str, typer.Option(help="セッションID")],
    out: Annotated[Path, typer.Option(help="復元した結果の出力先（ファイルなら入力と同じ形式）")],
    session_pass_env: PassEnvOption = None,
    config: ConfigOption = None,
) -> None:
    """AIの返事からミノを脱がせる。"""
    cfg = _load_config(config)
    office_file = is_office(input_file.name)
    if office_file and out.suffix.lower() != input_file.suffix.lower():
        _fail(f"出力先は入力と同じ形式（{input_file.suffix}）にしてください", 2)
    if out.resolve() == input_file.resolve():
        _fail("出力先が入力と同じです", 2)
    data = _read_bytes(input_file) if office_file else b""
    text = "" if office_file else _read_text(input_file)
    password = _password(session_pass_env, confirm=False)
    try:
        loaded = _store(cfg, keep=session).load(session, password)
    except (SessionError, WrongPasswordError) as e:
        _fail(str(e))
    factor: Decimal | None = workflow.scale_factor(loaded)
    if office_file:
        from kakuremino.formats import office

        try:
            restored, report = office.restore_bytes(input_file.name, data, loaded.mappings, factor)
        except FormatError as e:
            _fail(f"ファイルを読めません: {input_file.name}（{e}）", 2)
        _write(out, restored)
    else:
        report = restore_text(text, loaded.mappings, factor)
        _write(out, report.text.encode())
    typer.echo(f"{report.restored}か所を元にもどしました: {out}")
    for label, items in (
        ("書き方がゆれていたトークン", report.fuzzy),
        ("要確認：対応表にないトークン", report.unknown),
        ("要確認：元に戻せない表記", report.irreversible),
        ("参考：使われなかったトークン", report.unused),
        ("参考：割り戻した金額", [f"{a} → {b}" for a, b in report.estimates]),
    ):
        if items:
            typer.echo(f"{label}: {'、'.join(items)}")


@sessions_app.command("list")
def sessions_list(config: ConfigOption = None) -> None:
    """対応表の一覧を表示する。"""
    for info in _store(_load_config(config)).list():
        when = info.created_at.strftime("%Y-%m-%d %H:%M")
        typer.echo(f"{info.session_id}  {when}  {info.count}件  {info.memo}")


@sessions_app.command("delete")
def sessions_delete(
    session_id: str,
    yes: Annotated[bool, typer.Option("--yes", help="確認を省略する")] = False,
    config: ConfigOption = None,
) -> None:
    """対応表を削除する（元に戻せなくなる）。"""
    store = SessionStore(_load_config(config).store.session_dir)
    if not yes:
        typer.confirm("削除すると、この対応表では元に戻せなくなります。よいですか？", abort=True)
    try:
        store.delete(session_id)
    except SessionError as e:
        _fail(str(e))
    typer.echo("削除しました")
