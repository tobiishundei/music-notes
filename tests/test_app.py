import json
import random
import sqlite3

import pytest
from flask.testing import FlaskClient

from music_notes import db, listening, musicbrainz, shuffle, spotify, web
from music_notes.app import create_app
from music_notes.worker import COVER_TRIES, Worker

PORT = 5000
ALBUM = "https://open.spotify.com/album/" + "a" * 22
JPEG = b"\xff\xd8\xff" + b"x" * 20


def song(letter):
    return f"https://open.spotify.com/track/{letter * 22}"


def artist(name):
    return [{"name": name}]


def edition(mbid, title="Candy", by="Lee Morgan", tracks=2, year="2007", form="CD"):
    return {"id": mbid, "title": title, "artist-credit": artist(by), "date": year,
            "media": [{"format": form, "track-count": tracks}]}


RELEASE = {
    "id": "m1", "title": "Candy", "date": "2007", "artist-credit": artist("Lee Morgan"),
    "release-group": {"id": "g1", "first-release-date": "1957-11-18",
                      "genres": [{"name": "jazz", "count": 1}, {"name": "hard bop", "count": 5}]},
    "media": [{"format": "CD", "tracks": [
        {"title": "Candy (Remastered 2007)", "length": 425400, "artist-credit": artist("Lee Morgan"),
         "recording": {"id": "r1", "first-release-date": "2007", "relations": [{"work": {"relations": [
             {"type": "composer", "artist": {"name": "Alex Kramer"}},
             {"type": "lyricist", "artist": {"name": "Someone"}}]}}]}},
        {"title": "Who Do You Love (take 2)", "length": None, "artist-credit": artist("Guest"),
         "recording": {"id": "r2", "first-release-date": "1955"}}]}]}


class Site:
    """外部の代わり。URL の一部 → 返事（例外なら投げる）。"""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def __call__(self, url):
        self.asked.append(url)
        for part, answer in self.answers.items():
            if part in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer if isinstance(answer, bytes) or answer is None else json.dumps(answer).encode()
        return None


class Browser(FlaskClient):
    """アプリ自身の画面から送ったのと同じ形で送る。"""

    def open(self, *args, headers=None, **more):
        own = {"Host": f"127.0.0.1:{PORT}", "Origin": f"http://127.0.0.1:{PORT}"}
        return super().open(*args, headers={**own, **(headers or {})}, **more)


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "音楽 data" / "library.db"
    db.prepare(path)
    return path


@pytest.fixture
def client(path):
    app = create_app(path, PORT)
    app.test_client_class = Browser
    return app.test_client()


def run(path, site):
    worker = Worker(path, site, gap=0)
    for _ in range(20):
        if worker.work_once() is not True:
            break
    return worker


def library(client):
    return client.get("/api/library").json


def full_site(**more):
    return Site(**{**{"/ws/2/url": {"relations": [{"release": {"id": "m1"}}]}, "release/m1?": RELEASE,
                      "release/m1/front": JPEG}, **more})


@pytest.fixture
def album(client, path):
    number = client.post("/api/albums", json={"link": ALBUM}).json["id"]
    run(path, full_site())
    return number


# Spotify の URL

@pytest.mark.parametrize("text", [ALBUM, ALBUM + "?si=secret", "spotify:album:" + "a" * 22,
                                  "https://open.spotify.com/intl-ja/album/" + "a" * 22, "open.spotify.com/album/" + "a" * 22])
def test_album_url_is_cleaned(text):
    assert spotify.album_url(text) == ALBUM


@pytest.mark.parametrize("text", ["", song("b"), "https://evil.example/?https://open.spotify.com/album/" + "a" * 22, ALBUM + "a"])
def test_other_urls_are_not_albums(text):
    assert spotify.album_url(text) is None


def test_track_urls_keep_order_and_repeats():
    text = f"{song('b')}?si=1\nspotify:track:{'c' * 22}\r\nhttps://open.spotify.com/intl-ja/track/{'b' * 22}"
    assert spotify.track_urls(text) == [song("b"), song("c"), song("b")]


# 取り込み

def test_album_is_saved_at_once_then_filled(client, path):
    client.post("/api/albums", json={"link": ALBUM + "?si=x"})
    assert library(client)["albums"][0]["waiting"]
    run(path, full_site())
    data = library(client)
    one, (first, second) = data["albums"][0], data["tracks"]
    assert (one["title"], one["artist"], one["state"], one["link"]) == ("Candy", "Lee Morgan", "done", ALBUM)
    assert one["genres"] == ["hard bop", "jazz"] and one["has_cover"]
    assert (first["title"], first["year"], first["length"], first["composer"]) == ("Candy", 1957, 425, "Alex Kramer")
    assert (second["title"], second["artist"], second["year"], second["length"]) == ("Who Do You Love (take 2)", "Guest", 1955, None)
    assert first["genre"] == ""  # 候補から選ぶ


def test_cover_falls_back_to_the_group(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    run(path, full_site(**{"release/m1/front": None, "release-group/g1/front": JPEG}))
    assert client.get("/covers/1?v=1").data == JPEG


def test_unknown_link_searches_by_name_and_asks(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    run(path, Site(**{"/ws/2/url": None, "oembed": {"title": "Candy (Remastered)"}, "/ws/2/release?": {"releases": [
        edition("x1", title="Candy Girl"), edition("m1"), edition("m2", year="1958", form="Digital Media"),
        edition("m3", tracks=9)]}}))
    one = library(client)["albums"][0]
    assert one["state"] == "choose"
    # 同じ名前と曲数の盤は1つにまとまり、配信の盤が代表になる
    assert [(c["mbid"], c["tracks"], c["year"]) for c in one["choices"]] == [("m2", 2, 1958), ("m3", 9, 2007), ("x1", 2, 2007)]
    assert client.post("/api/albums/1/choose", json={"mbid": "other"}).status_code == 400
    assert client.post("/api/albums/1/choose", json={"mbid": "m2"}).status_code == 200
    run(path, Site(**{"release/m2?": RELEASE}))
    assert len(library(client)["tracks"]) == 2


def test_same_kind_of_editions_need_no_question(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    run(path, full_site(**{"/ws/2/url": {"relations": [{"release": {"id": "m1"}}, {"release": {"id": "m2"}}]},
                           "/ws/2/release?": {"releases": [edition("m1", year="1957"), edition("m2")]}}))
    assert library(client)["albums"][0]["state"] == "done"


def test_nothing_found_can_be_entered_by_hand(client, path):
    client.post("/api/albums", json={"title": "自主制作", "artist": "友人"})
    run(path, Site(**{"/ws/2/release?": {"releases": []}}))
    assert library(client)["albums"][0]["problem"]
    assert client.post("/api/albums/1/tracks", json={"titles": "一曲目\n\n 二曲目 "}).status_code == 201
    data = library(client)
    assert data["albums"][0]["state"] == "done" and data["albums"][0]["title"] == "自主制作"
    assert [(t["position"], t["title"]) for t in data["tracks"]] == [(1, "一曲目"), (2, "二曲目")]


def test_search_again_with_other_names(client, path):
    client.post("/api/albums", json={"title": "Cnady"})
    run(path, Site())
    client.post("/api/albums/1/search", json={"title": "Candy", "artist": "Lee Morgan"})
    site = Site(**{"/ws/2/release?": {"releases": [edition("m1")]}})
    run(path, site)
    assert "Lee+Morgan" in site.asked[0] and library(client)["albums"][0]["choices"]


@pytest.mark.parametrize("error", [web.Busy("503"), web.Offline("x")])
def test_busy_site_is_retried_and_answers_are_kept(client, path, error):
    client.post("/api/albums", json={"link": ALBUM})
    site = full_site(**{"release/m1?": error})
    worker = Worker(path, site, gap=0)
    assert worker.work_once() is True
    assert worker.work_once() is type(error)
    assert library(client)["albums"][0]["waiting"] and "やり直します" in library(client)["albums"][0]["problem"]
    site.answers["release/m1?"] = RELEASE
    assert worker.work_once() is True
    assert library(client)["albums"][0]["problem"] == ""


def test_cover_site_down_does_not_block_the_next_album(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    worker = Worker(path, full_site(**{"release/m1/front": web.Offline("x")}), gap=0)
    for _ in range(2 + COVER_TRIES):
        worker.work_once()
    one = library(client)["albums"][0]
    assert one["state"] == "done" and "ジャケット" in one["problem"] and len(library(client)["tracks"]) == 2
    client.post("/api/albums/1/cover/find", json={})
    run(path, full_site())
    assert library(client)["albums"][0]["has_cover"]


def test_unreadable_answer_stops_only_that_album(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    run(path, full_site(**{"release/m1?": b"<html>"}))
    assert library(client)["albums"][0]["state"] == "choose"


def test_deleting_during_fetch_leaves_nothing(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    inner = full_site()

    def fetch(url):
        if "release/m1?" in url:
            client.delete("/api/albums/1")
        return inner(url)

    run(path, fetch)
    assert library(client) == {"albums": [], "tracks": [], "playlists": [], "settings": {"sides": False}}


# 編集

def test_wrong_and_repeated_links_are_explained(client):
    assert "曲の URL" in client.post("/api/albums", json={"link": song("b")}).json["error"]
    assert client.post("/api/albums", json={"link": "https://example.com"}).status_code == 400
    assert client.post("/api/albums", json={"link": ALBUM}).status_code == 201
    assert "もう入っています" in client.post("/api/albums", json={"link": ALBUM + "?si=2"}).json["error"]


def test_every_tag_can_be_edited(client, album):
    track = library(client)["tracks"][0]["id"]
    sent = {"title": "飴", "artist": "A", "composer": "B", "genre": "C", "comment": "D\nE", "year": "1958",
            "disc": "2", "position": "7", "rating": 4, "length": "1:02:03", "link": song("b") + "?si=1"}
    assert client.patch(f"/api/tracks/{track}", json=sent).status_code == 200
    saved = next(t for t in library(client)["tracks"] if t["id"] == track)
    assert {**sent, "year": 1958, "disc": 2, "position": 7, "length": 3723, "link": song("b")}.items() <= saved.items()
    client.patch(f"/api/tracks/{track}", json={"year": "", "length": ""})
    saved = next(t for t in library(client)["tracks"] if t["id"] == track)
    assert saved["year"] is None and saved["length"] is None


@pytest.mark.parametrize("wrong", [{"title": " "}, {"year": "57"}, {"year": "abc"}, {"position": ""}, {"rating": 6},
                                   {"length": "4:99"}, {"link": "https://example.com"}, {"title": 5}])
def test_wrong_values_change_nothing(client, album, wrong):
    before = library(client)
    assert client.patch("/api/tracks/1", json={"genre": "changed", **wrong}).status_code == 400
    assert library(client) == before


def test_album_edit_changes_only_the_sent_tags_of_all_songs(client, album):
    client.patch(f"/api/albums/{album}", json={"genre": "hard bop", "fresh": False})
    data = library(client)
    assert [t["genre"] for t in data["tracks"]] == ["hard bop"] * 2
    assert [t["year"] for t in data["tracks"]] == [1957, 1955] and not data["albums"][0]["fresh"]


def test_song_links_follow_the_order_and_a_mismatch_is_told(client, album):
    url = f"/api/albums/{album}/links"
    answer = client.post(url, json={"text": song("b")})
    assert answer.status_code == 409 and "2 曲" in answer.json["error"]
    assert [t["link"] for t in library(client)["tracks"]] == ["", ""]
    client.post(url, json={"text": song("b") + "\n" + song("c")})
    assert [t["link"] for t in library(client)["tracks"]] == [song("b"), song("c")]
    assert client.post(url, json={"text": song("d"), "force": True}).json["count"] == 1
    assert [t["link"] for t in library(client)["tracks"]] == [song("d"), song("c")]


def test_cover_by_hand(client, album):
    url = f"/api/albums/{album}/cover"
    assert client.put(url, data=b"<svg onload=alert(1)>").status_code == 400
    png = b"\x89PNG\r\n\x1a\n123"
    assert client.put(url, data=png).status_code == 200
    answer = client.get(f"/covers/{album}")
    assert answer.data == png and answer.mimetype == "image/png"
    assert library(client)["albums"][0]["cover_version"] == 2


def test_cover_by_hand_survives_the_fetch(client, path):
    client.post("/api/albums", json={"link": ALBUM})
    client.put("/api/albums/1/cover", data=b"\x89PNG\r\n\x1a\nmine")
    run(path, full_site())
    assert client.get("/covers/1").data.endswith(b"mine") and len(library(client)["tracks"]) == 2


def test_delete(client, album):
    client.delete("/api/tracks/1")
    assert len(library(client)["tracks"]) == 1
    client.delete(f"/api/albums/{album}")
    assert library(client) == {"albums": [], "tracks": [], "playlists": [], "settings": {"sides": False}}


# 守りと控え

def test_other_sites_cannot_use_the_app(client):
    assert client.get("/api/library", headers={"Host": "evil.example"}).status_code == 403
    assert client.post("/api/albums", json={"link": ALBUM}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert "default-src 'self'" in client.get("/").headers["Content-Security-Policy"]


def test_daily_backup(client, path):
    folder = path.parent / "backups"
    db.back_up(path, "2026-01-01")
    assert not folder.exists()  # 空のデータでは作らない
    client.post("/api/albums", json={"title": "A"})
    for day in range(1, 10):
        db.back_up(path, f"2026-01-0{day}")
    kept = sorted(folder.iterdir())
    assert [p.name for p in kept] == [f"library-2026-01-0{day}.db" for day in range(3, 10)]
    with db.connect(kept[-1]) as con:
        assert con.execute("SELECT title FROM albums").fetchone()[0] == "A"


def test_data_of_another_version_is_left_alone(path):
    with db.connect(path) as con:
        con.execute("PRAGMA user_version = 9")
    with pytest.raises(RuntimeError):
        db.prepare(path)


def test_failed_change_is_undone(path):
    with pytest.raises(sqlite3.IntegrityError), db.connect(path) as con:
        con.execute("INSERT INTO albums (title) VALUES ('x')")
        con.execute("INSERT INTO tracks (album_id, position, title) VALUES (99, 1, 'y')")
    with db.connect(path) as con:
        assert con.execute("SELECT count(*) FROM albums").fetchone()[0] == 0


@pytest.mark.parametrize("text, plain", [
    ("So What (Remastered 2025)", "So What"), ("So What - 2009 Remaster", "So What"), ("So What [digitally remastered]", "So What"),
    ("So What (live)", "So What (live)"), ("Remastered", "Remastered"), ("Don’t", "Don't")])
def test_plain_title(text, plain):
    assert musicbrainz.plain_title(text) == plain


# 再生した曲に URL を付ける

def heard(**more):
    return {"link": song("b"), "title": "Candy - Remastered 2007", "album": "CANDY (Rudy Van Gelder Edition)",
            "disc": 1, "position": 1, **more}


def links(client):
    return [t["link"] for t in library(client)["tracks"]]


def test_played_song_gets_its_link_once(client, path, album):
    listener = listening.Listener(path, heard)
    listener.check()
    listener.check()
    assert links(client) == [song("b"), ""] and (listener.count, listener.title) == (1, "Candy")


@pytest.mark.parametrize("other", [{"title": "Personality"}, {"album": "Another"}, {"position": 2}, {"disc": 2}, {"album": ""}])
def test_song_that_does_not_match_is_ignored(client, path, album, other):
    listening.Listener(path, lambda: heard(**other)).check()
    assert links(client) == ["", ""]


def test_played_song_never_replaces_a_link(client, path, album):
    client.patch("/api/tracks/1", json={"link": song("z")})
    listening.Listener(path, heard).check()
    assert links(client)[0] == song("z")


def test_same_song_in_two_albums_is_left_alone(client, path, album):
    client.post("/api/albums", json={"title": "Candy"})
    run(path, Site())
    client.post("/api/albums/2/tracks", json={"titles": "Candy"})
    listening.Listener(path, heard).check()
    assert not any(links(client))


def test_reading_what_spotify_shows():
    def answer(url):
        values = {"xesam:url": url, "xesam:title": "T", "xesam:album": "A", "xesam:discNumber": 1, "xesam:trackNumber": 2}
        return {"type": "a{sv}", "data": {name: {"type": "s", "data": value} for name, value in values.items()}}

    assert listening.read(answer(song("b"))) == {"link": song("b"), "title": "T", "album": "A", "disc": 1, "position": 2}
    assert listening.read(answer("https://open.spotify.com/ad/1")) is None
    assert listening.read({"data": {}}) is None and listening.read(None) is None


def test_quit_only_from_the_own_page(path):
    called = []
    app = create_app(path, PORT, quit=lambda: called.append(1))
    app.test_client_class = Browser
    client = app.test_client()
    assert client.post("/api/quit", headers={"Origin": "https://evil.example"}).status_code == 403 and not called
    assert client.post("/api/quit").status_code == 200 and called == [1]


# プレイリスト

def playlists(client):
    return [(p["name"], p["tracks"]) for p in library(client)["playlists"]]


def test_playlist_keeps_order_and_skips_doubles(client, album):
    number = client.post("/api/playlists", json={"name": " 夜 ", "tracks": [2, 2, 999]}).json["id"]
    assert playlists(client) == [("夜", [2])]
    assert client.post(f"/api/playlists/{number}/tracks", json={"tracks": [1, 2]}).json == {"added": 1}
    assert playlists(client) == [("夜", [2, 1])]
    client.patch(f"/api/playlists/{number}", json={"tracks": [1, 2]})
    client.patch(f"/api/playlists/{number}", json={"name": "朝"})
    assert playlists(client) == [("朝", [1, 2])]


def test_deleting_songs_and_playlists(client, album):
    client.post("/api/playlists", json={"name": "a", "tracks": [1, 2]})
    client.delete("/api/tracks/1")
    assert playlists(client) == [("a", [2])]
    client.delete("/api/playlists/1")
    assert playlists(client) == [] and len(library(client)["tracks"]) == 1
    client.post("/api/playlists", json={"name": "b", "tracks": [2]})
    client.delete(f"/api/albums/{album}")
    assert playlists(client) == [("b", [])]


def test_bad_playlist_requests_change_nothing(client, album):
    client.post("/api/playlists", json={"name": "a", "tracks": [1]})
    assert client.post("/api/playlists", json={"name": " "}).status_code == 400
    for tracks in ("1", ["1"], [True], None):
        assert client.patch("/api/playlists/1", json={"name": "x", "tracks": tracks}).status_code == 400
        assert client.post("/api/playlists/1/tracks", json={"tracks": tracks}).status_code == 400
    assert client.patch("/api/playlists/9", json={"name": "x"}).status_code == 404
    assert playlists(client) == [("a", [1])]


def test_old_data_is_kept_when_playlists_are_added(tmp_path):
    path = tmp_path / "library.db"
    con = sqlite3.connect(path)
    con.executescript(f"{db.SCHEMA} PRAGMA user_version = 1; INSERT INTO albums (title) VALUES ('Candy');")
    con.close()
    db.prepare(path)
    db.prepare(path)
    saved = tmp_path / "backups" / "library-before-playlists.db"
    for file, version in ((path, db.VERSION), (saved, 1)):
        with db.connect(file) as con:
            assert con.execute("PRAGMA user_version").fetchone()[0] == version
            assert con.execute("SELECT title FROM albums").fetchone()[0] == "Candy"
    with db.connect(path) as con:
        assert con.execute("SELECT count(*) FROM playlists").fetchone()[0] == 0
        assert not db.setting(con, "sides")


def test_old_data_is_kept_when_sides_are_added(tmp_path):
    path = tmp_path / "library.db"
    con = sqlite3.connect(path)
    con.executescript(f"{db.SCHEMA} {db.PLAYLISTS} PRAGMA user_version = 2; INSERT INTO albums (title) VALUES ('Candy');"
                      "INSERT INTO tracks (album_id, position, title) VALUES (1, 1, 'Candy');")
    con.close()
    db.prepare(path)
    assert (tmp_path / "backups" / "library-before-sides.db").exists()
    with db.connect(path) as con:
        assert tuple(con.execute("SELECT title, side, spot FROM tracks").fetchone()) == ("Candy", "", None)


def test_old_data_is_kept_when_meeting_is_added(tmp_path):
    path = tmp_path / "library.db"
    con = sqlite3.connect(path)
    con.executescript(f"{db.SCHEMA} {db.PLAYLISTS} {db.SIDES} PRAGMA user_version = 3; INSERT INTO albums (title) VALUES ('Candy');"
                      "INSERT INTO tracks (album_id, position, title, side) VALUES (1, 1, 'Candy', 'A');")
    con.close()
    db.prepare(path)
    assert (tmp_path / "backups" / "library-before-meeting.db").exists()
    with db.connect(path) as con:
        assert tuple(con.execute("SELECT title, side, met_on, met_by FROM tracks").fetchone()) == ("Candy", "A", "", "")


# いつ、何で知ったか

@pytest.mark.parametrize("given, kept", [
    ("2024/2/29", "2024-02-29"), ("2024-02-29", "2024-02-29"), ("２０２４年２月９日", "2024-02-09"),
    ("2024/2", "2024-02"), ("2024年2月", "2024-02"), ("1998", "1998"), ("1998年", "1998"), (" ", "")])
def test_the_day_can_be_as_exact_as_remembered(client, album, given, kept):
    assert client.patch("/api/tracks/1", json={"met_on": given, "met_by": " カフェの BGM "}).status_code == 200
    one = client.get("/api/library").json["tracks"][0]
    assert (one["met_on"], one["met_by"]) == (kept, "カフェの BGM")


@pytest.mark.parametrize("wrong", ["2023/2/29", "2024/13", "昨日", "24/1/1", "2024/1/1/1", "0000", "2999", 2024])
def test_a_wrong_day_changes_nothing(client, album, wrong):
    client.patch("/api/tracks/1", json={"met_on": "1998"})
    assert client.patch("/api/tracks/1", json={"met_on": wrong, "met_by": "x"}).status_code == 400
    one = client.get("/api/library").json["tracks"][0]
    assert (one["met_on"], one["met_by"]) == ("1998", "")


def test_meeting_can_be_given_to_a_whole_album(client, album):
    client.patch(f"/api/albums/{album}", json={"met_on": "1998/5", "met_by": "ラジオ"})
    assert [(t["met_on"], t["met_by"]) for t in client.get("/api/library").json["tracks"]] == [("1998-05", "ラジオ")] * 2


# 再生

def test_play_asks_spotify_only_for_songs_with_a_link(client, path, album):
    asked = []
    app = create_app(path, PORT, play=lambda link: asked.append(link) or True)
    app.test_client_class = Browser
    player = app.test_client()
    assert player.post("/api/tracks/1/play").json == {"played": False} and not asked
    player.patch("/api/tracks/1", json={"link": song("b")})
    assert player.post("/api/tracks/1/play").json == {"played": True} and asked == [song("b")]
    assert player.post("/api/albums/1/play").json == {"played": True} and asked[-1] == ALBUM
    assert player.post("/api/tracks/99/play").status_code == 404
    assert player.post("/api/playlists/1/play").status_code in (404, 405)
    assert player.post("/api/tracks/1/play", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/tracks/1/play").json == {"played": False}


def test_play_command(monkeypatch):
    ran = []

    def fake(command, **more):
        ran.append(command)
        return listening.subprocess.CompletedProcess(command, len(ran) - 1)

    monkeypatch.setattr(listening.subprocess, "run", fake)
    assert listening.play(song("b")) is True and listening.play(song("b")) is False
    assert ran[0][-3:] == ["OpenUri", "s", "spotify:track:" + "b" * 22] and "--auto-start=no" in ran[0]
    listening.play(ALBUM)
    assert ran[-1][-1] == "spotify:album:" + "a" * 22


# 初めて出たときの面と曲順

def pressing(mbid, tracks, form='12" Vinyl', date="1957"):
    """tracks は [(番号, 曲名, 録音の番号)] を、盤ごとに並べたもの。"""
    whole = {"id": mbid, "date": date, "status": "Official", "media": [
        {"format": form, "track-count": len(one),
         "tracks": [{"number": n, "title": title, "recording": {"id": r}} for n, title, r in one]} for one in tracks]}
    brief = {**whole, "media": [{k: v for k, v in medium.items() if k != "tracks"} for medium in whole["media"]]}
    return whole, brief


def editions_site(*pressings, **more):
    return {**{f"release/{whole['id']}?fmt=json&inc=recordings": whole for whole, _ in pressings},
            "release-group=g1": {"release-count": len(pressings), "releases": [brief for _, brief in pressings]}, **more}


def owned(*titles):
    return [{"id": i, "title": title, "mbid": f"r{i}"} for i, title in enumerate(titles, 1)]


def find(site, tracks):
    return musicbrainz.find_sides(lambda url: json.loads(Site(**site)(url) or b"null"), "g1", tracks)


def test_sides_and_bonus_come_from_the_first_lp():
    first = pressing("p1", [[("A1", "Two", "x"), ("A2", "One", "r1"), ("B1", "Three", "y")]])
    later = pressing("p2", [[("A1", "One", "r1")]], date="1990")
    assert find(editions_site(later, first), owned("One", "Two (Remastered 2001)", "Three", "Three (alternate take)")) == [
        {"form": "LP", "year": 1957, "first": True, "order": [[2, "A"], [1, "A"], [3, "B"]], "missing": []}]


def test_lp_without_side_letters_gives_way_to_a_later_one():
    plain = pressing("p1", [[("1", "One", "r1"), ("2", "Two", "r2")]])
    later = pressing("p2", [[("A", "One", "r1"), ("B", "Two", "r2")]], date="1980")
    one, = find(editions_site(plain, later), owned("One", "Two"))
    assert (one["year"], one["first"], one["order"]) == (1980, False, [[1, "A"], [2, "B"]])
    assert find(editions_site(plain), owned("One", "Two")) == []


def test_second_record_continues_the_letters():
    double = pressing("p1", [[("A1", "One", "r1"), ("B1", "Two", "r2")], [("A1", "Three", "r3"), ("B1", "Four", "r4")]])
    assert [side for _, side in find(editions_site(double), owned("One", "Two", "Three", "Four"))[0]["order"]] == list("ABCD")


def test_cd_comes_first_when_both_are_original():
    cd = pressing("p1", [[("1", "One", "r1"), ("2", "Two", "r2")]], "CD", "1999-03")
    lp = pressing("p2", [[("A1", "One", "r1"), ("B1", "Two", "r2")]], date="1999")
    reissue = pressing("p3", [[("1", "One", "r1")]], "CD", "2015")
    found = find(editions_site(reissue, lp, cd), owned("One", "Two", "Bonus"))
    assert [(one["form"], one["order"]) for one in found] == [("CD", [[1, "1"], [2, "1"]]), ("LP", [[1, "A"], [2, "B"]])]


def test_cd_before_cds_existed_is_ignored():
    songs = [("A1", "One", "r1")]
    found = find(editions_site(pressing("p1", [songs]), pressing("p2", [songs], "CD")), owned("One"))
    assert [one["form"] for one in found] == ["LP"]


def test_numbered_parts_are_not_mixed_up():
    lp = pressing("p1", [[("A1", "Another Brick, Part 1", "x"), ("A2", "Another Brick, Part 2", "y"), ("B1", "Colour", "z")]])
    one, = find(editions_site(lp), owned("Another Brick, Part 2", "Color"))
    assert one["order"] == [[1, "A"], [2, "B"]] and one["missing"] == ["Another Brick, Part 1"]


LP = pressing("p1", [[("A1", "Candy", "r1")]])


def test_nothing_is_asked_while_the_setting_is_off(client, path, album):
    site = Site(**editions_site(LP))
    assert client.post("/api/sides/find").status_code == 400
    assert client.post(f"/api/albums/{album}/sides/find").status_code == 400
    with db.connect(path) as con:
        con.execute("UPDATE albums SET sides_state = 'wait'")
    run(path, site)
    assert site.asked == [] and client.get("/api/heard").json["sides"] is None


def test_new_album_looks_for_sides_when_on(client, path):
    client.patch("/api/settings", json={"sides": True})
    client.post("/api/albums", json={"link": ALBUM})
    run(path, full_site(**editions_site(LP)))
    data = library(client)
    assert data["settings"] == {"sides": True} and data["albums"][0]["sides_state"] == "found"
    assert [t["side"] for t in data["tracks"]] == ["", ""]  # 確かめるまで入れない


def test_all_albums_are_searched_stopped_and_accepted(client, path, album):
    client.patch("/api/settings", json={"sides": True})
    assert client.get("/api/heard").json["sides"]["new"] == 1
    assert client.post("/api/sides/find").json["wait"] == 1
    assert client.post("/api/sides/stop").json["new"] == 1
    client.post("/api/sides/find")
    run(path, Site(**editions_site(LP)))
    assert client.get("/api/heard").json["sides"]["sure"] == 1
    assert client.post("/api/sides/accept").json["done"] == 1
    assert [(t["side"], t["spot"]) for t in library(client)["tracks"]] == [("A", 1), ("+", 2)]


def test_sides_by_hand_are_kept(client, path, album):
    client.patch("/api/settings", json={"sides": True})
    url = f"/api/albums/{album}/sides"
    assert client.put(url, json={"tracks": [[2, "A"], [1, "B"]]}).status_code == 200
    client.post(url + "/find")
    run(path, Site(**editions_site(LP)))
    assert client.post("/api/sides/accept").status_code == 200  # 手で入れたものは、まとめて入れても変わらない
    client.patch("/api/settings", json={"sides": False})
    tracks = library(client)["tracks"]
    assert [(t["id"], t["side"], t["spot"], t["position"]) for t in tracks] == [(1, "B", 2, 1), (2, "A", 1, 2)]
    client.put(url, json={"tracks": [[1, ""], [2, ""]]})
    assert [(t["side"], t["spot"]) for t in library(client)["tracks"]] == [("", None), ("", None)]


@pytest.mark.parametrize("rows", [None, [[1, "A"]], [[1, "A"], [1, "A"]], [[1, "a"], [2, "A"]], [[1, "0"], [2, "A"]],
                                  [[1, "A"], [2, "B"], [9, "B"]], [["1", "A"], [2, "B"]]])
def test_wrong_sides_change_nothing(client, album, rows):
    assert client.put(f"/api/albums/{album}/sides", json={"tracks": rows}).status_code == 400
    assert {t["side"] for t in library(client)["tracks"]} == {""}


def test_busy_site_keeps_the_sides_waiting(client, path, album):
    client.patch("/api/settings", json={"sides": True})
    client.post("/api/sides/find")
    assert Worker(path, Site(**{"release-group=g1": web.Busy("503")}), gap=0).work_once() is web.Busy
    assert client.get("/api/heard").json["sides"]["wait"] == 1


def test_unreadable_sides_do_not_stop_the_rest(client, path, album):
    client.patch("/api/settings", json={"sides": True})
    client.post("/api/sides/find")
    run(path, Site(**{"release-group=g1": b"<html>"}))
    assert client.get("/api/heard").json["sides"]["none"] == 1


def test_usual_edition_is_preferred_to_a_limited_one():
    usual = [[("1", "One", "r1"), ("2", "Two", "r2")]]
    limited = pressing("p0", [*usual, [("1", "Extra", "r3")]], "CD", "1999-01")
    found = find(editions_site(limited, pressing("p1", usual, "CD", "1999-02"), pressing("p2", usual, "CD", "1999-03")),
                 owned("One", "Two", "Extra", "Later bonus"))
    assert found[0]["order"] == [[1, "1"], [2, "1"]]


# シャッフル

def songs(albums=12, length=lambda n: 180 + n * 37 % 200, artists=5):
    """1枚につき A面3曲、B面3曲、ボーナス1曲。元の曲順は、今の曲順の逆。"""
    return [{"id": a * 10 + i, "album_id": a, "artist": "", "album_artist": f"artist{a % artists}", "link": f"link{a}-{i}",
             "length": length(a * 10 + i), "side": "AAABBB+"[i], "spot": 6 - i if i < 6 else 7}
            for a in range(1, albums + 1) for i in range(7)]


def ids(tracks):
    return [t["id"] for t in tracks]


@pytest.mark.parametrize("seed", range(20))
def test_time_is_met_closely_with_songs(seed):
    some = songs(60)
    found = shuffle.make(some, ids(some), "track", 7200, rng=random.Random(seed))
    assert abs(sum(map(shuffle.seconds, found)) - 7200) <= 90  # 一番短い曲の半分
    assert len({c["tracks"][0]["id"] for c in found}) == len(found)
    assert all(a["artist"] != b["artist"] for a, b in zip(found, found[1:]))


@pytest.mark.parametrize("seed", range(20))
def test_sides_stay_whole_and_apart(seed):
    some = songs()
    found = shuffle.make(some, ids(some), "side", 3 * 3600, rng=random.Random(seed))
    for chunk in found:
        first = 5 if chunk["side"] == "B" else 2
        assert ids(chunk["tracks"]) == [chunk["album"] * 10 + first - i for i in range(3)]
    assert all(a["album"] != b["album"] for a, b in zip(found, found[1:]))
    assert abs(sum(map(shuffle.seconds, found)) - 3 * 3600) <= 600


def test_albums_keep_the_first_order_and_bonus_goes_last():
    some = songs(1)
    assert ids(shuffle.make(some, [10], "album")[0]["tracks"]) == [15, 14, 13, 12, 11, 10]
    whole, = shuffle.make(some, [11], "album", bonus=True)
    assert whole["tracks"][-1]["side"] == "+" and [t["spot"] for t in whole["tracks"][:6]] == [1, 2, 3, 4, 5, 6]


def test_album_without_sides_is_one_piece_in_the_present_order():
    some = [{**t, "side": "", "spot": None} for t in songs(1)]
    one, = shuffle.make(some, [12], "side")
    assert ids(one["tracks"]) == ids(some)


def test_lp_only_leaves_out_discs_bonus_and_unknown():
    some = [{**t, "side": {2: "1", 3: ""}.get(t["album_id"], t["side"])} for t in songs(3)]
    found = shuffle.make(some, ids(some), "side", bonus=True, lp=True)
    assert sorted((c["album"], c["side"]) for c in found) == [(1, "A"), (1, "B")]
    assert len(shuffle.make(some, ids(some), "album", lp=True)) == 3  # 片面のときだけ効く


def test_only_playable_songs_and_doubles_once():
    some = songs(2, artists=2)
    some[0]["link"], some[1]["link"] = "", some[8]["link"]
    found = shuffle.make(some, ids(some), "track")
    links = [c["tracks"][0]["link"] for c in found]
    assert "" not in links and len(set(links)) == len(links) == 10


def test_busy_artist_is_not_repeated_when_avoidable():
    some = [t for t in songs(4) if t["album_id"] == 1 or t["side"] == "A"]
    many = [{**t, "side": "A", "album_artist": "one" if i % 2 else f"other{i}"} for i, t in enumerate(some[:15])]
    for seed in range(20):
        found = shuffle.make(many, ids(many), "track", rng=random.Random(seed))
        assert all(a["artist"] != b["artist"] for a, b in zip(found, found[1:]))


def test_shuffle_request(client, path, album):
    ask = lambda **more: client.post("/api/shuffle", json={"tracks": [1, 2], "unit": "album", **more})
    assert ask().status_code == 400  # URL がまだない
    client.post(f"/api/albums/{album}/links", json={"text": f"{song('b')} {song('c')}"})
    client.patch("/api/settings", json={"sides": True})
    client.put(f"/api/albums/{album}/sides", json={"tracks": [[2, "A"], [1, "+"]]})
    assert [c["tracks"] for c in ask().json["chunks"]] == [[2]]
    assert [c["tracks"] for c in ask(bonus=True).json["chunks"]] == [[2, 1]]
    assert [c["tracks"] for c in ask(unit="side", lp=True).json["chunks"]] == [[2]]
    client.patch("/api/settings", json={"sides": False})
    assert "LP" in ask(unit="side", lp=True).json["error"]
    assert ask(minutes=60).json["chunks"] == [{"album": album, "side": "", "tracks": [1, 2], "seconds": 665}]
    assert ask(unit="disc").status_code == ask(minutes=0).status_code == ask(tracks="x").status_code == 400
    assert library(client)["playlists"] == []
