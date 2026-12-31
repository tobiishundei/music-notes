"""データの保存。ジャケットの画像も含めて、1つのファイルに入れる。"""

import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

VERSION = 4
KEEP_BACKUPS = 7
SCHEMA = """
CREATE TABLE albums (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    mbid TEXT NOT NULL DEFAULT '',
    group_mbid TEXT NOT NULL DEFAULT '',
    genres TEXT NOT NULL DEFAULT '[]',   -- ジャンルの候補（JSON）
    cover BLOB,
    cover_type TEXT NOT NULL DEFAULT '',
    cover_version INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'done',  -- url → search → (choose) → release → cover → done
    problem TEXT NOT NULL DEFAULT '',
    choices TEXT NOT NULL DEFAULT '[]',  -- 盤の候補（JSON）
    fresh INTEGER NOT NULL DEFAULT 1,    -- 取り込んだあと、まだ確認していない
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX album_link ON albums(link) WHERE link <> '';
CREATE TABLE tracks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    disc INTEGER NOT NULL DEFAULT 1,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    artist TEXT NOT NULL DEFAULT '',     -- 空欄なら、アルバムアーティストと同じ
    composer TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',
    year INTEGER,
    length INTEGER,                      -- 秒
    rating INTEGER NOT NULL DEFAULT 0,
    comment TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    mbid TEXT NOT NULL DEFAULT ''
);
CREATE INDEX track_album ON tracks(album_id, disc, position);
"""
PLAYLISTS = """
CREATE TABLE playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE playlist_tracks (
    playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
    track_id INTEGER NOT NULL REFERENCES tracks(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    PRIMARY KEY (playlist_id, track_id)
);
CREATE INDEX playlist_track ON playlist_tracks(track_id);
"""
# side は、LP の面（A〜Z）、CD や配信のディスク番号（1〜99）、ボーナス（+）、未設定（空）
SIDES = """
ALTER TABLE tracks ADD COLUMN side TEXT NOT NULL DEFAULT '';
ALTER TABLE tracks ADD COLUMN spot INTEGER;                      -- 初めて出たときの曲順
ALTER TABLE albums ADD COLUMN sides TEXT NOT NULL DEFAULT '[]';  -- 面の候補（JSON）
ALTER TABLE albums ADD COLUMN sides_state TEXT NOT NULL DEFAULT '';  -- 空（まだ）→ wait → found か none → done
CREATE TABLE settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# met_on は、分かるところまで（2026、2026-12、2026-12-31）。met_by は自由な文
MEETING = """
ALTER TABLE tracks ADD COLUMN met_on TEXT NOT NULL DEFAULT '';   -- いつ知ったか
ALTER TABLE tracks ADD COLUMN met_by TEXT NOT NULL DEFAULT '';   -- 何で知ったか
"""
# 前の形式 → (移す前に残す控えの名前, 加えるもの)
CHANGES = {1: ("library-before-playlists.db", PLAYLISTS), 2: ("library-before-sides.db", SIDES),
           3: ("library-before-meeting.db", MEETING)}


def default_path():
    root = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(root) / "music-notes" / "library.db"


@contextmanager
def connect(path):
    """最後まで進めば保存し、途中で失敗すれば元に戻す。"""
    with closing(sqlite3.connect(path, timeout=10)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        with con:
            yield con


def prepare(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as con:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            con.executescript(f"BEGIN; {SCHEMA} {PLAYLISTS} {SIDES} {MEETING} PRAGMA user_version = {VERSION}; COMMIT;")
        elif version in CHANGES:
            # 形式を変える前のデータを残す。日ごとの控えとは名前が違うので、自動では消えない
            folder = path.parent / "backups"
            folder.mkdir(exist_ok=True)
            _copy(con, folder / CHANGES[version][0])
            added = " ".join(CHANGES[n][1] for n in range(version, VERSION))
            con.executescript(f"BEGIN; {added} PRAGMA user_version = {VERSION}; COMMIT;")
        elif version != VERSION:
            raise RuntimeError(f"このデータは別の版のアプリで作られています（形式 {version}）: {path}")


def setting(con, name):
    """チェックの設定。初めはどれもオフ。"""
    row = con.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    return bool(row) and row["value"] == "1"


def _copy(con, target):
    part = target.with_suffix(".part")
    part.unlink(missing_ok=True)
    with closing(sqlite3.connect(part)) as copy:
        con.backup(copy)
    part.replace(target)


def back_up(path, today=None):
    """1日1回、控えを作る。空のデータでは作らず、古い控えも消さない。"""
    folder = path.parent / "backups"
    target = folder / f"library-{today or date.today().isoformat()}.db"
    with connect(path) as con:
        if target.exists() or not con.execute("SELECT 1 FROM albums LIMIT 1").fetchone():
            return
        folder.mkdir(exist_ok=True)
        _copy(con, target)
    for old in sorted(folder.glob("library-????-??-??.db"))[:-KEEP_BACKUPS]:
        old.unlink()
