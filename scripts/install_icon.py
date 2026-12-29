"""アプリ一覧に music-notes のアイコンを登録する。フォルダーを移したら、もう一度実行する。

登録: uv run python scripts/install_icon.py
削除: uv run python scripts/install_icon.py --remove
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def target():
    data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(data) / "applications" / "music-notes.desktop"


def entry(root):
    # アイコンからの起動では uv が見つからないことがあるので、Python を直接指定する
    python = str(root / ".venv" / "bin" / "python").replace("%", "%%")
    return f"""[Desktop Entry]
Type=Application
Name=music-notes
Comment=サブスクの曲を、mp3 のタグのように管理する
Exec="{python}" -m music_notes
Path={root}
Icon={root / "music_notes" / "static" / "icon.svg"}
Terminal=false
StartupNotify=false
Categories=AudioVideo;Audio;
Keywords=music;spotify;音楽;
"""


if __name__ == "__main__":
    file = target()
    if "--remove" in sys.argv:
        file.unlink(missing_ok=True)
        print(f"削除しました: {file}")
    else:
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(entry(ROOT), encoding="utf-8")
        print(f"登録しました: {file}")
