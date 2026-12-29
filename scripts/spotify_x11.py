"""Spotify（Flatpak 版）を、いつものアイコンから X11 方式で開くようにする。

Linux 版 1.2.95 は、Wayland 方式だと曲のコピーと貼り付けが効かないため（X11 方式では、逆にドラッグが使えない）。
元のアイコンは変えず、同じ名前の写しを自分用の場所に置く。写しのほうが優先される。

設定: uv run python scripts/spotify_x11.py
解除: uv run python scripts/spotify_x11.py --remove
"""

import os
import subprocess
import sys
from pathlib import Path

NAME = "com.spotify.Client.desktop"
MARK = "X-Music-Notes=x11"
DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
SOURCES = [root / "exports" / "share" / "applications" / NAME for root in (DATA / "flatpak", Path("/var/lib/flatpak"))]


def convert(text):
    run = "flatpak run "
    if text.count(run) != 1 or not text.startswith("[Desktop Entry]\n"):
        raise SystemExit("Spotify のアイコンの形が、想定と違います。何も変えていません。")
    return (text.replace(run, run + "--nosocket=wayland --socket=x11 ")
            .replace("[Desktop Entry]\n", f"[Desktop Entry]\n{MARK}\n", 1))


def refresh(folder):
    """曲のリンク（spotify:…）の開き先を更新する。しないと、曲名を押しても開かなくなる。"""
    subprocess.run(["update-desktop-database", str(folder)], check=True)


if __name__ == "__main__":
    target = DATA / "applications" / NAME
    if target.exists() and MARK not in target.read_text(encoding="utf-8"):
        raise SystemExit(f"別に作られた設定があるので、何も変えていません: {target}")
    if "--remove" in sys.argv:
        target.unlink(missing_ok=True)
        refresh(target.parent)
        print("解除しました。Spotify を閉じて開き直すと、元の方式に戻ります。")
    else:
        source = next((file for file in SOURCES if file.exists()), None)
        if not source:
            raise SystemExit("Flatpak 版の Spotify が見つかりません。")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(convert(source.read_text(encoding="utf-8")), encoding="utf-8")
        refresh(target.parent)
        print("設定しました。Spotify を閉じて、アイコンから開き直してください。")
