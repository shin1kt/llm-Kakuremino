FROM mcr.microsoft.com/devcontainers/python:3.12-bookworm

# GitHub CLI
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
      -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
 && chmod go+r /usr/share/keyrings/githubcli-archive-keyring.gpg \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
      > /etc/apt/sources.list.d/github-cli.list

# OCR（Tesseract 日本語）、日本語フォント、Ollama 中継用の socat
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      gh jq ripgrep socat fonts-noto-cjk \
      tesseract-ocr tesseract-ocr-jpn tesseract-ocr-jpn-vert \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

USER vscode
ENV PATH="/home/vscode/.local/bin:${PATH}"
# ボリュームのマウント先。先に作っておくと所有者が vscode になる
RUN mkdir -p /home/vscode/.claude \
 && curl -fsSL https://claude.ai/install.sh | bash
