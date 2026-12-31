"""画面と、画面から呼ばれる操作。"""

import json
import re
import sqlite3
import unicodedata
from datetime import date

from flask import Flask, Response, abort, jsonify, render_template, request

from . import db, shuffle, spotify
from .worker import image_type

HOST = "127.0.0.1"
APP_ID = "music-notes-table"
WAITING = ("url", "search", "release", "cover")


class Bad(Exception):
    """利用者にそのまま見せる、受け付けられない理由。"""


def _text(value, name, limit=500, needed=False):
    if not isinstance(value, str):
        raise Bad(f"{name}を読めませんでした。")
    value = value.strip()
    if needed and not value:
        raise Bad(f"{name}を入れてください。")
    if len(value) > limit:
        raise Bad(f"{name}が長すぎます。")
    return value


def _number(value, name, low, high, needed=False):
    text = str("" if value is None else value).strip()
    if not text and not needed:
        return None
    if not re.fullmatch(r"[0-9]{1,6}", text) or not low <= int(text) <= high:
        raise Bad(f"{name}は {low}〜{high} の数字で入れてください。")
    return int(text)


def _length(value):
    text = str(value or "").strip()
    match = re.fullmatch(r"(?:([0-9]{1,2}):)?([0-9]{1,3}):([0-5][0-9])", text)
    if text and not match:
        raise Bad("長さは 4:05 の形で入れてください。")
    return (int(match[1] or 0) * 3600 + int(match[2]) * 60 + int(match[3]) or None) if match else None


def _day(value):
    """年月日。分からなければ、年だけ、年と月だけでもよい。"""
    text = unicodedata.normalize("NFKC", _text(value, "知った日"))
    match = re.fullmatch(r"([0-9]{4})(?:[-/.年]([0-9]{1,2})(?:[-/.月]([0-9]{1,2})日?|月)?|年)?", text)
    if not text:
        return ""
    try:
        if not match:
            raise ValueError
        first = date(int(match[1]), int(match[2] or 1), int(match[3] or 1))
    except ValueError:
        raise Bad("知った日は 2026/12/31 の形で入れてください。2026 や 2026/12 でもかまいません。") from None
    if first > date.today():
        raise Bad("知った日が、今日より先になっています。")
    return first.isoformat()[:10 if match[3] else 7 if match[2] else 4]


def _track_link(value):
    text = _text(value, "曲の URL")
    found = spotify.track_urls(text)
    if text and len(found) != 1:
        raise Bad("Spotify の曲の URL を1つ入れてください。")
    return found[0] if found else ""


TRACK = {
    "title": lambda v: _text(v, "曲名", needed=True),
    "artist": lambda v: _text(v, "アーティスト"),
    "composer": lambda v: _text(v, "作曲者"),
    "genre": lambda v: _text(v, "ジャンル"),
    "comment": lambda v: _text(v, "コメント", 10_000),
    "year": lambda v: _number(v, "年", 1000, 2999),
    "disc": lambda v: _number(v, "ディスク番号", 1, 999, True),
    "position": lambda v: _number(v, "曲番号", 1, 999, True),
    "rating": lambda v: _number(v, "評価", 0, 5, True),
    "length": _length,
    "met_on": _day,
    "met_by": lambda v: _text(v, "知ったきっかけ"),
    "link": _track_link,
}
SHARED = ("genre", "year", "composer", "met_on", "met_by")  # アルバムの全曲へまとめて入れられる項目


def _set(con, table, where, values):
    con.execute(f"UPDATE {table} SET {', '.join(f'{name} = ?' for name in values)} WHERE {where[0]} = ?",
                [*values.values(), where[1]])


def _tracks(value):
    """曲の番号の並び。重なりは最初の1つだけにする。"""
    if not isinstance(value, list) or len(value) > 10_000 or any(type(n) is not int for n in value):
        abort(400)
    return list(dict.fromkeys(value))


# 候補があり、まだ面を入れていないアルバム
FOUND = ("SELECT id, sides FROM albums WHERE sides_state = 'found' "
         "AND NOT EXISTS (SELECT 1 FROM tracks WHERE album_id = albums.id AND side <> '')")


def _sure(album):
    """見比べなくても入れてよい候補。形が1つだけで、初めの年の盤と全曲が合うもの。"""
    choices = json.loads(album["sides"])
    return choices[0] if len(choices) == 1 and choices[0]["first"] and not choices[0]["missing"] else None


def _side_counts(con):
    rows = con.execute("SELECT sides_state, group_mbid, state FROM albums").fetchall()
    return {**{name: sum(row["sides_state"] == name for row in rows) for name in ("wait", "found", "none", "done")},
            "new": sum(not row["sides_state"] and row["group_mbid"] != "" and row["state"] == "done" for row in rows),
            "sure": sum(_sure(row) is not None for row in con.execute(FOUND))}


def _set_sides(con, album, order):
    """[(曲の番号, 面)] を、初めて出たときの曲順として入れる。"""
    con.executemany("UPDATE tracks SET side = ?, spot = ? WHERE id = ? AND album_id = ?",
                    [(side, spot if side else None, number, album) for spot, (number, side) in enumerate(order, 1)])
    _set(con, "albums", ("id", album), {"sides_state": "done" if any(side for _, side in order) else ""})


def _fill(con, playlist, ids):
    """プレイリストの中身を、この並びに入れ替える。もうない曲は飛ばす。"""
    con.execute("DELETE FROM playlist_tracks WHERE playlist_id = ?", (playlist,))
    con.executemany("INSERT INTO playlist_tracks (playlist_id, track_id, position) "
                    "SELECT ?, id, ? FROM tracks WHERE id = ?", [(playlist, i, n) for i, n in enumerate(ids, 1)])


def _playlist_ids(con, playlist):
    return [row["track_id"] for row in con.execute(
        "SELECT track_id FROM playlist_tracks WHERE playlist_id = ? ORDER BY position", (playlist,))]


def create_app(path, port, wake=lambda: None, listener=None, quit=lambda: None, play=lambda link: False):
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 12_000_000
    own = f"{HOST}:{port}"

    @app.before_request
    def reject_outside_requests():
        # ほかのサイトから、このアプリを読んだり操作したりできないようにする
        if request.host != own:
            abort(403)
        if request.method not in ("GET", "HEAD") and request.headers.get("Origin") != f"http://{own}":
            abort(403)

    @app.after_request
    def add_headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob:; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.errorhandler(Bad)
    def bad(error):
        return jsonify(error=str(error)), 400

    def body():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else abort(400)

    def find(con, table, number):
        return con.execute(f"SELECT * FROM {table} WHERE id = ?", (number,)).fetchone() or abort(404)

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/ping")
    def ping():
        return APP_ID

    @app.post("/api/quit")
    def stop():
        quit()
        return jsonify(ok=True)

    @app.get("/api/heard")
    def heard():
        """再生した曲に自動で付けた URL の数。画面が、読み直すかどうかを決めるために使う。"""
        with db.connect(path) as con:
            sides = _side_counts(con) if db.setting(con, "sides") else None
        return jsonify(count=listener.count if listener else 0, title=listener.title if listener else "", sides=sides)

    @app.get("/api/library")
    def library():
        with db.connect(path) as con:
            albums = [dict(row) for row in con.execute(
                "SELECT id, title, artist, link, mbid, group_mbid, genres, choices, state, problem, fresh, created_at, "
                "cover_version, cover IS NOT NULL AS has_cover, sides, sides_state FROM albums ORDER BY id DESC")]
            tracks = [dict(row) for row in con.execute("SELECT * FROM tracks ORDER BY album_id DESC, disc, position, id")]
            playlists = [{**dict(row), "tracks": _playlist_ids(con, row["id"])}
                         for row in con.execute("SELECT id, name FROM playlists ORDER BY id DESC")]
            settings = {"sides": db.setting(con, "sides")}
        for album in albums:
            album.update(sides=json.loads(album["sides"]), genres=json.loads(album["genres"]), choices=json.loads(album["choices"]),
                         waiting=album["state"] in WAITING)
        return jsonify(albums=albums, tracks=tracks, playlists=playlists, settings=settings)

    @app.post("/api/albums")
    def add_album():
        data = body()
        link = _text(data.get("link", ""), "URL")
        if link:
            url = spotify.album_url(link)
            if not url:
                raise Bad("これは曲の URL です。アルバムの URL を貼ってください。" if spotify.track_urls(link)
                          else "Spotify のアルバムの URL を貼ってください。")
            values = {"link": url, "state": "url"}
        else:
            values = {"title": _text(data.get("title", ""), "アルバム名", needed=True),
                      "artist": _text(data.get("artist", ""), "アーティスト"), "state": "search"}
        try:
            with db.connect(path) as con:
                number = con.execute(f"INSERT INTO albums ({', '.join(values)}) VALUES "
                                     f"({', '.join('?' * len(values))})", [*values.values()]).lastrowid
        except sqlite3.IntegrityError:
            raise Bad("このアルバムは、もう入っています。") from None
        wake()
        return jsonify(id=number), 201

    @app.patch("/api/albums/<int:number>")
    def edit_album(number):
        data = body()
        values, shared = {}, {}
        if "title" in data:
            values["title"] = _text(data["title"], "アルバム名", needed=True)
        if "artist" in data:
            values["artist"] = _text(data["artist"], "アルバムアーティスト")
        if "link" in data:
            link = _text(data["link"], "URL")
            values["link"] = spotify.album_url(link) or "" if link else ""
            if link and not values["link"]:
                raise Bad("Spotify のアルバムの URL を入れてください。")
        if data.get("fresh") is False:
            values["fresh"] = 0
        for name in SHARED:
            if name in data:
                shared[name] = TRACK[name](data[name])
        try:
            with db.connect(path) as con:
                find(con, "albums", number)
                if values:
                    _set(con, "albums", ("id", number), values)
                if shared:
                    _set(con, "tracks", ("album_id", number), shared)
        except sqlite3.IntegrityError:
            raise Bad("この URL は、別のアルバムで使われています。") from None
        return jsonify(ok=True)

    @app.delete("/api/albums/<int:number>")
    def delete_album(number):
        with db.connect(path) as con:
            find(con, "albums", number)
            con.execute("DELETE FROM albums WHERE id = ?", (number,))
        return jsonify(ok=True)

    @app.post("/api/albums/<int:number>/search")
    def search_album(number):
        """名前で探し直す。曲がすでにあるアルバムでは使わない。"""
        data = body()
        title = _text(data.get("title", ""), "アルバム名", needed=True)
        artist = _text(data.get("artist", ""), "アーティスト")
        with db.connect(path) as con:
            if find(con, "albums", number)["state"] != "choose":
                raise Bad("今は探し直せません。")
            _set(con, "albums", ("id", number),
                 {"title": title, "artist": artist, "state": "search", "problem": "", "choices": "[]"})
        wake()
        return jsonify(ok=True)

    @app.post("/api/albums/<int:number>/choose")
    def choose_release(number):
        mbid = body().get("mbid")
        with db.connect(path) as con:
            album = find(con, "albums", number)
            if album["state"] != "choose" or mbid not in [c["mbid"] for c in json.loads(album["choices"])]:
                raise Bad("この候補は選べません。")
            _set(con, "albums", ("id", number), {"mbid": mbid, "state": "release", "problem": ""})
        wake()
        return jsonify(ok=True)

    @app.post("/api/albums/<int:number>/tracks")
    def add_tracks(number):
        """曲名を1行に1つずつ書いて、最後のディスクの後ろに加える。"""
        data = body()
        titles = [_text(line, "曲名") for line in _text(data.get("titles", ""), "曲名", 50_000).splitlines()]
        titles = [title for title in titles if title]
        if not titles:
            raise Bad("曲名を1行に1つずつ入れてください。")
        with db.connect(path) as con:
            album = find(con, "albums", number)
            if album["state"] in ("url", "search", "release"):
                raise Bad("曲目を取得しています。終わってから追加してください。")
            last = con.execute("SELECT disc, position FROM tracks WHERE album_id = ? "
                               "ORDER BY disc DESC, position DESC LIMIT 1", (number,)).fetchone()
            disc, position = (last["disc"], last["position"]) if last else (1, 0)
            con.executemany("INSERT INTO tracks (album_id, disc, position, title) VALUES (?, ?, ?, ?)",
                            [(number, disc, position + i, title) for i, title in enumerate(titles, 1)])
            if album["state"] == "choose":
                values = {name: _text(data.get(name) or album[name], label, needed=name == "title")
                          for name, label in (("title", "アルバム名"), ("artist", "アーティスト"))}
                _set(con, "albums", ("id", number), {**values, "state": "done", "problem": "", "choices": "[]"})
        return jsonify(ok=True), 201

    @app.post("/api/albums/<int:number>/links")
    def set_links(number):
        """まとめて貼った曲の URL を、曲順に付ける。"""
        data = body()
        links = spotify.track_urls(_text(data.get("text", ""), "URL", 200_000))
        if not links:
            raise Bad("Spotify の曲の URL が見つかりません。")
        with db.connect(path) as con:
            find(con, "albums", number)
            ids = [row["id"] for row in con.execute(
                "SELECT id FROM tracks WHERE album_id = ? ORDER BY disc, position, id", (number,))]
            if len(ids) != len(links) and data.get("force") is not True:
                return jsonify(error=f"曲は {len(ids)} 曲、貼った URL は {len(links)} 件で、数が合いません。",
                               mismatch=True), 409
            con.executemany("UPDATE tracks SET link = ? WHERE id = ?", zip(links, ids))
        return jsonify(count=min(len(links), len(ids)))

    @app.patch("/api/settings")
    def edit_settings():
        on = body().get("sides")
        if type(on) is not bool:
            abort(400)
        with db.connect(path) as con:
            con.execute("INSERT INTO settings VALUES ('sides', ?) ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                        ("1" if on else "0",))
        wake()
        return jsonify(ok=True)

    @app.post("/api/sides/<any(find, stop, accept):work>")
    def all_sides(work):
        """登録済みのアルバムの面を、まとめて探す・止める・合っている候補を入れる。"""
        with db.connect(path) as con:
            if not db.setting(con, "sides"):
                raise Bad("設定がオフになっています。")
            if work == "find":
                con.execute("UPDATE albums SET sides_state = 'wait' WHERE sides_state = '' AND state = 'done' AND group_mbid <> ''")
            elif work == "stop":
                con.execute("UPDATE albums SET sides_state = '' WHERE sides_state = 'wait'")
            else:
                for album in con.execute(FOUND).fetchall():
                    if choice := _sure(album):
                        sides = dict(choice["order"])
                        rest = [row["id"] for row in con.execute(
                            "SELECT id FROM tracks WHERE album_id = ? ORDER BY disc, position, id", (album["id"],))
                                if row["id"] not in sides]
                        _set_sides(con, album["id"], [*choice["order"], *((n, "+") for n in rest)])
            counts = _side_counts(con)
        wake()
        return jsonify(counts)

    @app.post("/api/albums/<int:number>/sides/find")
    def find_sides(number):
        with db.connect(path) as con:
            album = find(con, "albums", number)
            if not db.setting(con, "sides") or album["state"] != "done" or not album["group_mbid"]:
                raise Bad("このアルバムの面は、自動では探せません。")
            _set(con, "albums", ("id", number), {"sides_state": "wait"})
        wake()
        return jsonify(ok=True)

    @app.put("/api/albums/<int:number>/sides")
    def set_sides(number):
        """全曲を、初めて出たときの曲順で受け取る。面をすべて空にすると、情報を消す。"""
        rows = body().get("tracks")
        if not isinstance(rows, list) or not all(
                isinstance(row, list) and len(row) == 2 and type(row[0]) is int and isinstance(row[1], str)
                and re.fullmatch(r"[A-Z]|[1-9][0-9]?|\+|", row[1]) for row in rows):
            abort(400)
        with db.connect(path) as con:
            find(con, "albums", number)
            own = [row["id"] for row in con.execute("SELECT id FROM tracks WHERE album_id = ?", (number,))]
            if sorted(own) != sorted(row[0] for row in rows):
                raise Bad("曲が変わっています。画面を開き直してください。")
            _set_sides(con, number, rows)
        return jsonify(ok=True)

    @app.put("/api/albums/<int:number>/cover")
    def set_cover(number):
        data = request.get_data()
        kind = image_type(data)
        if not kind:
            raise Bad("JPEG、PNG、WebP、GIF の画像を使ってください。")
        with db.connect(path) as con:
            album = find(con, "albums", number)
            _set(con, "albums", ("id", number), {
                "cover": data, "cover_type": kind, "cover_version": album["cover_version"] + 1,
                **({"state": "done", "problem": ""} if album["state"] in ("cover", "done") else {})})
        return jsonify(ok=True)

    @app.post("/api/albums/<int:number>/cover/find")
    def find_cover(number):
        with db.connect(path) as con:
            album = find(con, "albums", number)
            if album["state"] != "done" or not album["mbid"]:
                raise Bad("このアルバムのジャケットは、自動では探せません。")
            _set(con, "albums", ("id", number), {"state": "cover", "problem": ""})
        wake()
        return jsonify(ok=True)

    @app.get("/covers/<int:number>")
    def cover(number):
        with db.connect(path) as con:
            album = find(con, "albums", number)
        if not album["cover"]:
            abort(404)
        # URL に版の番号が付くので、画像が変われば URL も変わる
        return Response(album["cover"], mimetype=album["cover_type"],
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})

    @app.patch("/api/tracks/<int:number>")
    def edit_track(number):
        values = {name: TRACK[name](value) for name, value in body().items() if name in TRACK}
        if not values:
            abort(400)
        with db.connect(path) as con:
            find(con, "tracks", number)
            _set(con, "tracks", ("id", number), values)
        return jsonify(ok=True)

    @app.post("/api/<any(albums, tracks):table>/<int:number>/play")
    def play_link(table, number):
        with db.connect(path) as con:
            link = find(con, table, number)["link"]
        return jsonify(played=bool(link) and play(link))

    @app.delete("/api/tracks/<int:number>")
    def delete_track(number):
        with db.connect(path) as con:
            find(con, "tracks", number)
            con.execute("DELETE FROM tracks WHERE id = ?", (number,))
        return jsonify(ok=True)

    @app.post("/api/shuffle")
    def mix():
        """混ぜた結果を返すだけで、保存はしない。"""
        data = body()
        wanted, unit = _tracks(data.get("tracks")), data.get("unit")
        minutes = _number(data.get("minutes"), "時間", 1, 6000)
        if unit not in shuffle.UNITS:
            abort(400)
        with db.connect(path) as con:
            tracks = [dict(row) for row in con.execute(
                "SELECT tracks.id, album_id, tracks.artist, albums.artist AS album_artist, length, tracks.link, side, spot "
                "FROM tracks JOIN albums ON albums.id = album_id ORDER BY album_id, disc, position, tracks.id")]
            if not db.setting(con, "sides"):  # オフの間は、面の情報がないものとして扱う
                for track in tracks:
                    track.update(side="", spot=None)
        lp = data.get("lp") is True and unit == "side"
        found = shuffle.make(tracks, wanted, unit, minutes and minutes * 60, data.get("bonus") is True, lp)
        if not found:
            raise Bad("この範囲には、LP の面の情報を入れたアルバムがありません。" if lp else "この範囲には、曲の URL がある曲がありません。")
        return jsonify(chunks=[{"album": c["album"], "side": c["side"], "tracks": [t["id"] for t in c["tracks"]],
                                "seconds": shuffle.seconds(c)} for c in found])

    @app.post("/api/playlists")
    def add_playlist():
        data = body()
        name, ids = _text(data.get("name", ""), "名前", 200, needed=True), _tracks(data.get("tracks", []))
        with db.connect(path) as con:
            number = con.execute("INSERT INTO playlists (name) VALUES (?)", (name,)).lastrowid
            _fill(con, number, ids)
        return jsonify(id=number), 201

    @app.patch("/api/playlists/<int:number>")
    def edit_playlist(number):
        data = body()
        with db.connect(path) as con:
            find(con, "playlists", number)
            if "name" in data:
                _set(con, "playlists", ("id", number), {"name": _text(data["name"], "名前", 200, needed=True)})
            if "tracks" in data:
                _fill(con, number, _tracks(data["tracks"]))
        return jsonify(ok=True)

    @app.post("/api/playlists/<int:number>/tracks")
    def add_to_playlist(number):
        """最後に加える。もう入っている曲は、そのままにする。"""
        ids = _tracks(body().get("tracks"))
        with db.connect(path) as con:
            find(con, "playlists", number)
            before = _playlist_ids(con, number)
            _fill(con, number, _tracks(before + ids))
            added = len(_playlist_ids(con, number)) - len(before)
        return jsonify(added=added), 201

    @app.delete("/api/playlists/<int:number>")
    def delete_playlist(number):
        with db.connect(path) as con:
            find(con, "playlists", number)
            con.execute("DELETE FROM playlists WHERE id = ?", (number,))
        return jsonify(ok=True)

    return app
