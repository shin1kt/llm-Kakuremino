import json
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from kakuremino.cli import app
from tests.fixtures import make_fixtures, make_office

runner = CliRunner()
TEXT = "山田商店\r\nsato@example.com 03-1234-5678 1,000円\r\n"


@pytest.fixture
def work(tmp_path: Path) -> Path:
    (tmp_path / "c.toml").write_text(
        f'[store]\nsession_dir = "{tmp_path}/s"\n'
        f'[detect]\ndictionary_csv = "{tmp_path}/d.csv"\nexclude_csv = "{tmp_path}/x.csv"\n'
        '[ollama]\nhost = "http://192.0.2.1:1"\n',
        encoding="utf-8",
    )
    (tmp_path / "d.csv").write_text("山田商店,ORG\n", encoding="utf-8")
    (tmp_path / "in.md").write_bytes(TEXT.encode())
    return tmp_path


def run(work: Path, *args: str, stdin: str | None = None) -> Result:
    return runner.invoke(
        app,
        [*args, "--config", str(work / "c.toml")],
        input=stdin,
        env={"KP": "pw"},
    )


def mask(work: Path, *args: str, stdin: str | None = None) -> Result:
    return run(
        work,
        "mask",
        str(work / "in.md"),
        "--out",
        str(work / "out.md"),
        "--session-pass-env",
        "KP",
        "--no-llm",
        *args,
        stdin=stdin,
    )


def session_id(result: Result) -> str:
    return result.output.rsplit("セッションID: ", 1)[1].strip()


def test_mask_and_restore(work: Path) -> None:
    result = mask(work, "--yes")
    assert result.exit_code == 0, result.output
    out = (work / "out.md").read_bytes().decode()
    assert out.endswith("[ORG_001]\r\n[EMAIL_001] [PHONE_001] [AMOUNT_001]\r\n")

    (work / "reply.md").write_bytes(out.split("\n\n", 1)[1].encode())
    restored = run(
        work,
        "restore",
        str(work / "reply.md"),
        "--session",
        session_id(result),
        "--out",
        str(work / "back.md"),
        "--session-pass-env",
        "KP",
    )
    assert restored.exit_code == 0, restored.output
    assert (work / "back.md").read_bytes() == TEXT.encode()

    sid = session_id(result)
    assert sid in run(work, "sessions", "list").output
    assert run(work, "sessions", "delete", sid, "--yes").exit_code == 0
    assert sid not in run(work, "sessions", "list").output


def test_review_can_be_declined(work: Path) -> None:
    result = mask(work, stdin="n\n")
    assert result.exit_code == 1
    assert sorted(p.name for p in work.iterdir()) == ["c.toml", "d.csv", "in.md"]


def test_review_file_is_applied(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dump = work / "det.json"

    def confirm(*_: object, **__: object) -> bool:
        rows = json.loads(dump.read_text(encoding="utf-8"))
        for row in rows:
            row["enabled"] = row["type"] != "ORG"
        dump.write_text(json.dumps(rows), encoding="utf-8")
        return True

    monkeypatch.setattr("typer.confirm", confirm)
    assert mask(work, "--dump-detections", str(dump)).exit_code == 0
    assert "山田商店" in (work / "out.md").read_text(encoding="utf-8")
    assert dump.exists()


def test_incomplete_detection_stops_unattended_run(work: Path) -> None:
    # 接続先が許可されていないので、LLM は使えない
    result = run(
        work,
        "mask",
        str(work / "in.md"),
        "--out",
        str(work / "out.md"),
        "--session-pass-env",
        "KP",
        "--yes",
    )
    assert result.exit_code == 1
    assert not (work / "out.md").exists()


def test_leak_stops_output(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("kakuremino.cli.find_leaks", lambda _, m: m)
    assert mask(work, "--yes").exit_code == 1
    assert not (work / "out.md").exists()


@pytest.mark.parametrize("args", [["--numbers", "x"], ["--out", "in.md"]])
def test_bad_options(work: Path, args: list[str]) -> None:
    args = [str(work / a) if a.endswith(".md") else a for a in args]
    assert mask(work, "--yes", *args).exit_code == 2
    assert (work / "in.md").read_bytes() == TEXT.encode()


@pytest.mark.parametrize("name", ["in.docx", "in.pdf"])
def test_unsupported_or_broken_file(work: Path, name: str) -> None:
    (work / name).touch()
    result = run(work, "mask", str(work / name), "--out", str(work / "o"), "--yes")
    assert result.exit_code == 2


def test_mask_pdf(work: Path) -> None:
    (work / "in.pdf").write_bytes(make_fixtures.with_extras())
    (work / "d.csv").write_text(f"{make_fixtures.META_AUTHOR},PERSON\n", encoding="utf-8")
    result = run(
        work,
        "mask",
        str(work / "in.pdf"),
        "--out",
        str(work / "out.md"),
        "--session-pass-env",
        "KP",
        "--no-llm",
        "--yes",
    )
    assert result.exit_code == 0, result.output
    assert "添付ファイルが1件" in result.output
    assert "人の目でもよく確かめてください" in result.output.replace("\n", "")
    out = (work / "out.md").read_text(encoding="utf-8")
    assert "<!-- page 1 -->" in out
    assert "作成者: [PERSON_001]" in out
    assert make_fixtures.META_AUTHOR not in out


def test_restore_rejects_pdf(work: Path) -> None:
    (work / "in.pdf").write_bytes(make_fixtures.one_column())
    result = run(
        work, "restore", str(work / "in.pdf"), "--session", "x", "--out", str(work / "o.md")
    )
    assert result.exit_code == 2


def _mask_office(work: Path, name: str, *extra: str, words: str = "") -> Result:
    (work / "d.csv").write_text(
        f"{make_office.PERSON},PERSON\n{make_office.ORG},ORG\n{words}", encoding="utf-8"
    )
    return run(
        work,
        "mask",
        str(work / name),
        "--out",
        str(work / "out.md"),
        *extra,
        "--session-pass-env",
        "KP",
        "--no-llm",
        "--yes",
    )


def test_mask_and_restore_docx(work: Path) -> None:
    (work / "in.docx").write_bytes(make_office.docx_file())
    result = _mask_office(work, "in.docx", "--file-out", str(work / "masked.docx"))
    assert result.exit_code == 0, result.output
    assert "マスク済みファイル" in result.output
    masked = (work / "masked.docx").read_bytes()
    from kakuremino.formats.office import extract_bytes

    text = extract_bytes("m.docx", masked).text
    assert make_office.PERSON not in text and "[PERSON_001]" in text
    session = result.output.split("セッションID: ")[1].split()[0]

    restored = run(
        work,
        "restore",
        str(work / "masked.docx"),
        "--session",
        session,
        "--out",
        str(work / "restored.docx"),
        "--session-pass-env",
        "KP",
    )
    assert restored.exit_code == 0, restored.output
    back = extract_bytes("r.docx", (work / "restored.docx").read_bytes()).body
    assert back == extract_bytes("i.docx", make_office.docx_file()).body


def test_mask_xlsx_reports_file_notices(work: Path) -> None:
    (work / "in.xlsx").write_bytes(make_office.xlsx_file())
    result = _mask_office(
        work,
        "in.xlsx",
        "--file-out",
        str(work / "masked.xlsx"),
        words=f"{make_office.AMOUNT},AMOUNT\n",
    )
    assert result.exit_code == 0, result.output
    assert "文字列にしました" in result.output.replace("\n", "")


@pytest.mark.parametrize(
    ("name", "file_out"), [("in.md", "o.docx"), ("in.docx", "o.xlsx"), ("in.docx", "in.docx")]
)
def test_file_out_must_match_input(work: Path, name: str, file_out: str) -> None:
    (work / "in.docx").write_bytes(make_office.docx_file())
    result = _mask_office(work, name, "--file-out", str(work / file_out))
    assert result.exit_code == 2


def test_restore_office_needs_same_suffix(work: Path) -> None:
    (work / "in.docx").write_bytes(make_office.docx_file())
    result = run(
        work, "restore", str(work / "in.docx"), "--session", "x", "--out", str(work / "o.md")
    )
    assert result.exit_code == 2


def test_leaking_file_is_not_written(work: Path) -> None:
    (work / "in.docx").write_bytes(make_office.docx_paragraphs("担当 山田", "太郎 です"))
    # 本文では段落の区切りをはさんで1語として見つかるが、ファイルでは置き換えられない
    result = _mask_office(work, "in.docx", "--file-out", str(work / "masked.docx"))
    assert result.exit_code == 1
    assert "ファイルは作りませんでした" in result.output
    assert not (work / "masked.docx").exists()
    assert not (work / "out.md").exists()


def test_missing_password(work: Path) -> None:
    result = run(
        work,
        "mask",
        str(work / "in.md"),
        "--out",
        str(work / "o.md"),
        "--session-pass-env",
        "NOPE",
        "--no-llm",
        "--yes",
    )
    assert result.exit_code == 2


@pytest.mark.parametrize("error", [KeyboardInterrupt, EOFError])
def test_interrupted_review_leaves_no_file(
    work: Path, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    def confirm(*_: object, **__: object) -> bool:
        assert (work / "out.md.detections.json").exists()
        raise error

    monkeypatch.setattr("typer.confirm", confirm)
    assert mask(work).exit_code != 0
    assert not (work / "out.md.detections.json").exists()


@pytest.mark.parametrize("option", ["--file-out", "--pdf-out"])
def test_mask_pdf_writes_masked_pdf(work: Path, option: str) -> None:
    (work / "in.pdf").write_bytes(make_fixtures.to_redact())
    words = f"{make_fixtures.REDACT_NAME},PERSON\n{make_fixtures.REDACT_ORG},ORG\n"
    result = _mask_office(work, "in.pdf", option, str(work / "masked.pdf"), words=words)
    assert result.exit_code == 0, result.output
    from kakuremino.config import PdfConfig
    from kakuremino.formats.pdf.extract import extract_bytes

    text = extract_bytes((work / "masked.pdf").read_bytes(), PdfConfig()).text
    assert make_fixtures.REDACT_NAME not in text and make_fixtures.REDACT_ORG not in text
    assert "[PERSON_001]" in text


def test_pdf_file_out_must_be_pdf(work: Path) -> None:
    (work / "in.pdf").write_bytes(make_fixtures.to_redact())
    result = _mask_office(work, "in.pdf", "--file-out", str(work / "o.docx"))
    assert result.exit_code == 2
