"""Spotify アプリが PC 内に公開している再生中の情報（MPRIS）を読み、登録済みの曲に URL を付ける。

Spotify を操作するのは、利用者が曲名やジャケットを押して再生を頼んだときだけ。外部とは通信しない。
"""

import json
import shutil
import sqlite3
import subprocess
import threading

from . import db, spotify
from .musicbrainz import same, search_title

SECONDS = 1  # 曲を続けて送っても取りこぼしにくい間隔
PLAYER = ["org.mpris.MediaPlayer2.spotify", "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player"]
CALL = ["busctl", "--user", "--json=short", "--auto-start=no", "--timeout=3"]
COMMAND = [*CALL, "get-property", *PLAYER, "Metadata"]


def playing():
    """再生中の曲。Spotify が動いていない、曲ではない（広告など）ときは None。"""
    try:
        done = subprocess.run(COMMAND, capture_output=True, timeout=5)
        return read(json.loads(done.stdout)) if done.returncode == 0 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def play(link):
    """起動中の Spotify に、曲かアルバムの再生を頼む。頼めなければ False。

    リンクを開くだけだと、Snap 版では再生中の曲が切り替わらない。
    """
    uri = ":".join(["spotify", *link.rsplit("/", 2)[-2:]])  # …/album/番号 → spotify:album:番号
    try:
        return subprocess.run([*CALL, "call", *PLAYER, "OpenUri", "s", uri], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def read(answer):
    try:
        data = {name: value["data"] for name, value in answer["data"].items()}
        links = spotify.track_urls(data["xesam:url"])
        return {"link": links[0], "title": data["xesam:title"], "album": data["xesam:album"],
                "disc": int(data.get("xesam:discNumber") or 1), "position": int(data["xesam:trackNumber"])}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return None


def same_title(ours, theirs):
    """Spotify は曲名の後ろに「 - Live At …」などを付けるので、片方がもう片方の始まりならよい。"""
    ours, theirs = same(ours), same(theirs)
    return bool(ours and theirs) and (ours.startswith(theirs) or theirs.startswith(ours))


def attach(con, song):
    """アルバム名、番号、曲名がそろって合う曲が1つだけあり、URL が空なら付ける。付けた曲名を返す。"""
    album = same(search_title(song["album"]))
    found = [row for row in con.execute(
        "SELECT t.id, t.title, t.link, a.title AS album FROM tracks t JOIN albums a ON a.id = t.album_id "
        "WHERE t.disc = ? AND t.position = ?", (song["disc"], song["position"]))
        if album and same(search_title(row["album"])) == album and same_title(row["title"], song["title"])]
    if len(found) != 1 or found[0]["link"]:
        return None
    # 調べている間に手で入れられていたら、そちらを残す
    changed = con.execute("UPDATE tracks SET link = ? WHERE id = ? AND link = ''", (song["link"], found[0]["id"])).rowcount
    return found[0]["title"] if changed else None


class Listener:
    def __init__(self, path, playing=playing):
        self.path, self.playing = path, playing
        self.stopped = threading.Event()
        self.count, self.title = 0, ""  # 付けた数と、最後に付けた曲

    def start(self):
        if shutil.which(COMMAND[0]):
            threading.Thread(target=self.run, daemon=True).start()

    def stop(self):
        self.stopped.set()

    def check(self):
        song = self.playing()
        if song:
            with db.connect(self.path) as con:
                title = attach(con, song)
            if title:
                self.title = title
                self.count += 1

    def run(self):
        while not self.stopped.wait(SECONDS):
            try:
                self.check()
            except sqlite3.Error:
                pass  # ほかの保存と重なっただけなので、次の回で付ける
