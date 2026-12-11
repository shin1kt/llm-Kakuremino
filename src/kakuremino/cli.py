"""CLI エントリポイント。"""

from pathlib import Path
from typing import Annotated

import typer

from kakuremino.config import ConfigError, load_config
from kakuremino.doctor import Status, run_checks

# 例外時にローカル変数（原文を含みうる）を画面に出さない
app = typer.Typer(
    help="カクレミノ：秘匿情報にミノをかぶせるツール",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)

_COLORS = {
    Status.OK: typer.colors.GREEN,
    Status.WARN: typer.colors.YELLOW,
    Status.NG: typer.colors.RED,
}


@app.callback()
def main() -> None:
    # コマンドが1つだけでもサブコマンドとして扱わせるために必要
    pass


@app.command()
def doctor(
    config: Annotated[
        Path | None, typer.Option(help="設定ファイル（既定: ~/.kakuremino/config.toml）")
    ] = None,
) -> None:
    """動作環境（Ollama・モデル・Tesseract）を確認する。"""
    try:
        cfg = load_config(config)
    except ConfigError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(2) from None

    checks = run_checks(cfg)
    for c in checks:
        typer.echo(
            f"{typer.style(f'[{c.status.value}]', fg=_COLORS[c.status])} {c.name}: {c.detail}"
        )
    if any(c.status is Status.NG for c in checks):
        raise typer.Exit(1)
