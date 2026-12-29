#!/usr/bin/env bash
# music-notes を使えるようにする。アイコンだけを消すときは --remove を付ける。
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

if [ "${1:-}" = "--remove" ]; then
  if [ -x .venv/bin/python ]; then
    .venv/bin/python scripts/install_icon.py --remove
  else
    rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/music-notes.desktop"
  fi
  echo "音楽データは残しています: ${XDG_DATA_HOME:-$HOME/.local/share}/music-notes"
  exit
fi

if [ "$(uname -s)" != "Linux" ]; then
  echo "music-notes は Linux 用です。" >&2
  exit 1
fi
if ! command -v uv >/dev/null; then
  echo "先に uv を入れてください: https://docs.astral.sh/uv/getting-started/installation/" >&2
  exit 1
fi

uv sync --locked --no-dev
.venv/bin/python scripts/install_icon.py
echo "準備ができました。アプリ一覧の music-notes から起動してください。"
