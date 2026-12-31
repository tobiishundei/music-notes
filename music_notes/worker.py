"""アルバムの情報を、裏で1つずつ取りに行く。途中で閉じても、次の起動で続きから取る。"""

import json
import sqlite3
import threading
import time

from . import db, musicbrainz, spotify, web

GAP = 1.1  # MusicBrainz への問い合わせは1秒に1回まで
COVER_TRIES = 4  # ジャケットは手でも入れられるので、長くは粘らない


def image_type(body):
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    return "image/gif" if body[:6] in (b"GIF87a", b"GIF89a") else None


def _choose(choices, problem=""):
    return {"state": "choose", "choices": json.dumps(choices, ensure_ascii=False), "problem": problem}


def _by_url(row, ask):
    mbids = musicbrainz.find_by_url(ask, row["link"])
    if len(mbids) == 1:
        return {"state": "release", "mbid": mbids[0]}
    if mbids and (choices := musicbrainz.find_by_ids(ask, mbids)):
        if len(choices) == 1:
            return {"state": "release", "mbid": choices[0]["mbid"]}
        return _choose(choices)
    try:
        title = spotify.album_name(row["link"], ask)
    except (web.Busy, web.Offline, web.Refused):
        title = ""  # 名前は利用者に聞ける
    if title:
        return {"state": "search", "title": title}
    return _choose([], "この URL からは分かりませんでした。アルバム名とアーティスト名で探してください。")


def _by_name(row, ask):
    choices = musicbrainz.find_by_name(ask, row["title"], row["artist"])
    return _choose(choices, "" if choices else "この名前では見つかりませんでした。")


def _pause(reason, failures):
    first, longest = (2, 15) if reason is web.Busy else (5, 300)
    return min(first * 2 ** min(failures - 1, 10), longest)


class Worker:
    def __init__(self, path, fetch=web.fetch, gap=GAP):
        self.path, self.fetch, self.gap = path, fetch, gap
        self.changed, self.stopped = threading.Event(), False
        self.answers = {}  # やり直すとき、取れた分をもう一度聞かない
        self.last = float("-inf")
        self.cover_failures = {}

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def wake(self):
        self.changed.set()

    def stop(self):
        self.stopped = True
        self.changed.set()

    def get(self, url):
        if url not in self.answers:
            polite = url.startswith(musicbrainz.ROOT)
            if polite:
                time.sleep(max(0, self.last + self.gap - time.monotonic()))
            try:
                self.answers[url] = self.fetch(url)
            finally:
                if polite:
                    self.last = time.monotonic()
        return self.answers[url]

    def ask(self, url):
        return web.read_json(self.get(url))

    def _cover(self, row):
        for url in musicbrainz.cover_urls(row["mbid"], row["group_mbid"]):
            body = self.get(url)
            if body and (kind := image_type(body)):
                return {"state": "done", "cover": body, "cover_type": kind,
                        "cover_version": row["cover_version"] + 1}
        return {"state": "done", "problem": "ジャケットは見つかりませんでした。"}

    def _step(self, row):
        """1段階だけ進め、(変える値, 加える曲) を返す。"""
        if row["state"] == "url":
            return _by_url(row, self.ask), []
        if row["state"] == "search":
            return _by_name(row, self.ask), []
        if row["state"] == "cover":
            return self._cover(row), []
        disc = musicbrainz.load(self.ask, row["mbid"])
        if not disc or not disc["tracks"]:
            return {"state": "choose", "problem": "この盤には曲目がありません。別の候補を選んでください。"}, []
        return {"state": "done" if row["cover"] else "cover", "title": disc["title"], "artist": disc["artist"],
                "group_mbid": disc["group_mbid"], "genres": json.dumps(disc["genres"], ensure_ascii=False),
                "choices": "[]"}, disc["tracks"]

    def _sides(self):
        """面の候補を1枚分探す。設定がオフの間は、外部に問い合わせない。"""
        with db.connect(self.path) as con:
            row = con.execute("SELECT id, group_mbid FROM albums WHERE sides_state = 'wait' AND state = 'done' "
                              "ORDER BY id DESC LIMIT 1").fetchone()
            if not row or not db.setting(con, "sides"):
                return None
            tracks = [dict(one) for one in con.execute(
                "SELECT id, title, mbid FROM tracks WHERE album_id = ? ORDER BY disc, position, id", (row["id"],))]
        try:
            found = musicbrainz.find_sides(self.ask, row["group_mbid"], tracks) if row["group_mbid"] else []
        except (web.Busy, web.Offline) as error:
            return type(error)
        except Exception:  # 読めない返事。手でも入れられるので、次へ進む
            found = []
        self.answers.clear()
        with db.connect(self.path) as con:
            # 探す間に手で入れたり、止めたりしていれば、何もしない
            con.execute("UPDATE albums SET sides = ?, sides_state = ? WHERE id = ? AND sides_state = 'wait'",
                        (json.dumps(found, ensure_ascii=False), "found" if found else "none", row["id"]))
        return True

    def work_once(self):
        """仕事がなければ None、進めば True、待ってやり直すなら例外の種類。"""
        with db.connect(self.path) as con:
            row = con.execute("SELECT * FROM albums WHERE state IN ('url', 'search', 'release', 'cover') "
                              "ORDER BY id LIMIT 1").fetchone()
        if not row:
            return self._sides()
        result, tracks = True, []
        try:
            values, tracks = self._step(row)
            values = {"problem": "", **values}
            self.answers.clear()
        except (web.Busy, web.Offline) as error:
            result = type(error)
            values = {"problem": "混み合っています。自動でやり直します。" if result is web.Busy
                      else "接続できません。自動でやり直します。"}
            if row["state"] == "cover":
                failures = self.cover_failures[row["id"]] = self.cover_failures.get(row["id"], 0) + 1
                if failures >= COVER_TRIES:
                    del self.cover_failures[row["id"]]
                    self.answers.clear()
                    result, values = True, {"state": "done", "problem": "ジャケットを取得できませんでした。"}
        except Exception as error:  # 1枚の失敗で、ほかのアルバムまで止めない
            self.answers.clear()
            values = {"state": "done" if row["state"] == "cover" else "choose",
                      "problem": f"取得した内容を読めませんでした（{error!r}）"[:300]}
        with db.connect(self.path) as con:
            # 取りに行く間に利用者が変えたり消したりしていれば、何もしない
            changed = con.execute(
                f"UPDATE albums SET {', '.join(f'{name} = ?' for name in values)} "
                "WHERE id = ? AND state = ? AND mbid = ? AND title = ? AND artist = ?",
                [*values.values(), *(row[n] for n in ("id", "state", "mbid", "title", "artist"))]).rowcount
            if changed and tracks:
                con.execute("DELETE FROM tracks WHERE album_id = ?", (row["id"],))
                con.executemany(
                    "INSERT INTO tracks (album_id, disc, position, title, artist, composer, year, length, mbid) "
                    "VALUES (:album_id, :disc, :position, :title, :artist, :composer, :year, :length, :mbid)",
                    [{**track, "album_id": row["id"]} for track in tracks])
                if db.setting(con, "sides"):
                    con.execute("UPDATE albums SET sides_state = 'wait' WHERE id = ?", (row["id"],))
        return result

    def run(self):
        failures = 0
        while not self.stopped:
            self.changed.clear()
            try:
                result = self.work_once()
            except sqlite3.Error:
                result = web.Offline
            if result is True:
                failures = 0
            elif result is None:
                self.changed.wait()
            else:
                failures += 1
                self.changed.wait(_pause(result, failures))
