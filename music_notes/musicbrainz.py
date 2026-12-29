"""MusicBrainz への問い合わせの組み立てと、返事の読み取り。get は URL を渡すと JSON を返す関数。"""

import re
import unicodedata
from urllib.parse import quote, urlencode

ROOT = "https://musicbrainz.org/ws/2/"
COVERS = "https://coverartarchive.org/"
# 印刷用の記号を、手で入力するときの記号にそろえる
_PLAIN = str.maketrans({"’": "'", "‘": "'", "‐": "-", "‑": "-"})
_REMASTER = r"(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?(?:\s+in)?(?:\s+\d{4})?(?:\s+version)?"


def _text(value):
    return " ".join((value or "").translate(_PLAIN).split())


def _year(value):
    match = re.match(r"(\d{4})(?:-|$)", value or "")
    return int(match[1]) if match and int(match[1]) else None


def _credit(item):
    return _text("".join(part.get("name", "") + part.get("joinphrase", "")
                         for part in item.get("artist-credit") or []))


def same(text):
    """表記の細かな違いを無視して比べるための形。"""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


def plain_title(text):
    """(Remastered 2025) などを除く。(take 2) や (live) は演奏の区別なので残す。"""
    text = _text(text)
    return re.sub(rf"\s*(?:\({_REMASTER}\)|\[{_REMASTER}\]|\s-\s+{_REMASTER})$", "", text, flags=re.I) or text


def search_title(text):
    """探すときだけ、末尾のかっこ書きを除く。"""
    short = re.sub(r"\s+-\s+(EP|Single)$", "", text.strip())
    while (cut := re.sub(r"\s*(\([^()]*\)|\[[^\[\]]*\])$", "", short)) != short:
        short = cut
    return short or text.strip()


def find_by_url(get, url):
    answer = get(f"{ROOT}url?fmt=json&inc=release-rels&resource={quote(url, safe='')}") or {}
    return list(dict.fromkeys(r["release"]["id"] for r in answer.get("relations", []) if "release" in r))


def _group(releases):
    """タグとしては同じ盤（名前・アーティスト・曲数が同じもの）を1つの候補にまとめる。"""
    groups = {}
    for release in releases:
        media = release.get("media") or []
        one = {"mbid": release["id"], "title": _text(release.get("title")), "artist": _credit(release),
               "year": _year(release.get("date")), "tracks": sum(m.get("track-count", 0) for m in media),
               "note": _text(release.get("disambiguation")),
               "digital": any(m.get("format") == "Digital Media" for m in media)}
        if one["tracks"]:
            groups.setdefault((same(one["title"]), same(one["artist"]), one["tracks"]), []).append(one)
    choices = []
    for members in groups.values():
        # 配信の盤があればそれを使う。年は、まとめた中で最も古いものを見せる
        best = dict(min(members, key=lambda m: (not m["digital"], m["year"] or 9999)))
        del best["digital"]
        best["year"] = min((m["year"] for m in members if m["year"]), default=None)
        best["editions"] = len(members)
        choices.append(best)
    return choices


def _search(get, query):
    answer = get(f"{ROOT}release?{urlencode({'fmt': 'json', 'limit': 100, 'query': query})}") or {}
    return _group(answer.get("releases", []))


def _quoted(text):
    return '"' + re.sub(r'([\\"])', r"\\\1", text) + '"'


def find_by_ids(get, mbids):
    return _search(get, f"reid:({' OR '.join(mbids)})")


def find_by_name(get, title, artist):
    query = f"release:{_quoted(search_title(title))}"
    found = _search(get, f"{query} AND artist:{_quoted(artist)}") if artist else []
    found = found or _search(get, query)  # アーティスト名の表記が違うだけのこともある
    wanted = same(search_title(title))
    return sorted(found, key=lambda c: (same(search_title(c["title"])) != wanted, -c["editions"]))


def _composer(recording):
    names = {"composer": [], "writer": []}
    for relation in recording.get("relations") or []:
        for one in (relation.get("work") or {}).get("relations") or []:
            name = _text((one.get("artist") or {}).get("name"))
            if name and name not in names.get(one.get("type"), [name]):
                names[one["type"]].append(name)
    return ", ".join(names["composer"] or names["writer"])


def _without_layers(media):
    """Hybrid SACD の、同じ曲が入った別の層を除く。"""
    kept, seen = [], []
    for medium in media:
        titles = [track.get("title") for track in medium.get("tracks") or []]
        if "layer" in (medium.get("format") or "") and titles in seen:
            continue
        seen.append(titles)
        kept.append(medium)
    return kept


def load(get, mbid):
    """盤の情報と全曲。登録がなければ None。"""
    release = get(f"{ROOT}release/{mbid}?fmt=json&inc=recordings+artist-credits+release-groups+genres"
                  "+artist-rels+recording-level-rels+work-rels+work-level-rels")
    if not release:
        return None
    group, artist = release.get("release-group") or {}, _credit(release)
    first = _year(group.get("first-release-date")) or _year(release.get("date"))
    tracks = []
    for disc, medium in enumerate(_without_layers(release.get("media") or []), 1):
        for position, track in enumerate(medium.get("tracks") or [], 1):
            recording = track.get("recording") or {}
            own = _credit(track)
            # 編集盤では曲の初出、再発盤ではアルバムの初出のほうが古い
            years = [y for y in (first, _year(recording.get("first-release-date"))) if y]
            tracks.append({"disc": disc, "position": position, "title": plain_title(track.get("title")),
                           "artist": "" if own == artist else own, "composer": _composer(recording),
                           "year": min(years, default=None), "mbid": recording.get("id") or "",
                           "length": round((track.get("length") or recording.get("length") or 0) / 1000) or None})
    genres = sorted(group.get("genres") or [], key=lambda g: (-g.get("count", 0), g["name"]))
    return {"title": _text(release.get("title")), "artist": artist, "group_mbid": group.get("id") or "",
            "genres": [g["name"] for g in genres], "tracks": tracks}


def cover_urls(mbid, group_mbid):
    return [f"{COVERS}{kind}/{number}/front-500"
            for kind, number in (("release", mbid), ("release-group", group_mbid)) if number]
