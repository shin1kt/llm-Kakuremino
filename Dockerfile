# カクレミノを使うためのイメージ（docker compose から使う。開発用は .devcontainer/）
FROM python:3.12-slim-bookworm

# OCR（Tesseract 日本語）、日本語フォント、中継用の socat
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      socat fonts-noto-cjk \
      tesseract-ocr tesseract-ocr-jpn tesseract-ocr-jpn-vert \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/

ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

WORKDIR /app
# 依存パッケージは、ソースを変えても入れなおさないよう先に入れる
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

COPY --chmod=755 docker/entrypoint.sh /usr/local/bin/entrypoint.sh

# ボリュームのマウント先。先に作っておくと所有者が app になる
RUN useradd --create-home --uid 1000 app \
 && install -d -m 700 -o app -g app /home/app/.kakuremino
USER app
WORKDIR /home/app
ENV PATH="/app/.venv/bin:${PATH}"

EXPOSE 8502
ENTRYPOINT ["entrypoint.sh"]
CMD ["kakuremino", "ui"]
