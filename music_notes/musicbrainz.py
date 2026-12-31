"""MusicBrainz への問い合わせの組み立てと、返事の読み取り。get は URL を渡すと JSON を返す関数。"""

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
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


def _form(medium):
    name = medium.get("format") or ""
    if "Vinyl" in name:
        return "LP"
    if name.endswith("CD") and "SACD" not in name and "VCD" not in name:
        return "CD"
    return "配信" if name == "Digital Media" else ""


def _editions(get, group):
    """アルバムの公式の盤。多いものでも300枚までしか見ない。"""
    found = []
    for offset in (0, 100, 200):
        query = {"fmt": "json", "release-group": group, "inc": "media", "limit": 100, "offset": offset}
        answer = get(f"{ROOT}release?{urlencode(query)}") or {}
        found += answer.get("releases", [])
        if offset + 100 >= answer.get("release-count", 0):
            break
    return [r for r in found if r.get("status") in (None, "Official") and _year(r.get("date"))]


def _sided(release, form):
    """[(面, 曲)]。LP の曲番号に面の記号がなければ None。"""
    found, disc, before = [], 0, set()
    for medium in release.get("media") or []:
        if _form(medium) != form:
            continue
        disc += 1
        sides = []
        for track in medium.get("tracks") or []:
            match = re.fullmatch(r"([A-Z])[-. ]?[0-9]*[a-z]?", (track.get("number") or "").strip())
            if form == "LP" and not match:
                return None
            sides.append(match[1] if form == "LP" else str(disc))
        if before & set(sides):  # 2枚目も A面から数えている盤
            step = ord(max(before)) - ord(min(sides)) + 1
            sides = [chr(ord(side) + step) for side in sides]
            if max(sides) > "Z":
                return None
        before |= set(sides)
        found += zip(sides, medium.get("tracks") or [])
    return found


def _alike(one, other):
    """綴りの少しの違い。Part 1 と Part 2 のような、数字の違いは別の曲。"""
    return (re.findall(r"\d+", one) == re.findall(r"\d+", other)
            and SequenceMatcher(None, one, other).ratio() >= .85)


def _match(sided, tracks):
    """元の盤の曲を、持っている曲に1つずつ当てはめる。([(曲の番号, 面)], 見つからない曲名)"""
    left, names = {t["id"]: t for t in tracks}, [same(plain_title(track.get("title"))) for _, track in sided]
    found = {}
    for test in (lambda i, t: t["mbid"] and t["mbid"] == (sided[i][1].get("recording") or {}).get("id"),
                 lambda i, t: same(plain_title(t["title"])) == names[i],
                 lambda i, t: _alike(same(plain_title(t["title"])), names[i])):
        for i in range(len(sided)):
            if i not in found and (hit := next((n for n, t in left.items() if test(i, t)), None)) is not None:
                found[i] = hit
                del left[hit]
    return ([[found[i], sided[i][0]] for i in range(len(sided)) if i in found],
            [_text(sided[i][1].get("title")) for i in range(len(sided)) if i not in found])


SIDE_TRIES = 5  # 1つの形につき、曲目まで読む盤の数


def find_sides(get, group, tracks):
    """初めて出たときの形の候補。tracks は持っている曲（id, title, mbid）を、今の曲順で渡す。"""
    editions = _editions(get, group)
    if not editions:
        return []
    first = min(_year(r["date"]) for r in editions)
    choices = []
    # CD が主流になる前は LP を先に見せる
    for form in ("LP", "CD", "配信") if first < 1988 else ("CD", "LP", "配信"):
        if form == "配信" and choices:
            break
        some = []
        for release in editions:
            size = sum(m.get("track-count", 0) for m in release.get("media") or [] if _form(m) == form)
            year = _year(release["date"])
            # LP の時代のアルバムは、再発の LP も面の手がかりになる。それ以外は、初めの年に出た形だけ
            if form == "CD" and year < 1982:  # CD がまだない年は、登録の間違い
                continue
            if size and (year <= first + 1 or form == "LP" and first < 1983):
                some.append((year, size, release["date"], release["id"]))
        # 同じ年の盤では、持っている曲数と同じもの、次に、よくある曲数のもの（限定盤ではないもの）を先に見る
        common, best = Counter((year, size) for year, size, _, _ in some), None
        some.sort(key=lambda s: (s[0], s[1] > len(tracks), s[1] != len(tracks), -common[s[:2]], *s[1:]))
        for year, _, _, mbid in some[:SIDE_TRIES]:
            sided = _sided(get(f"{ROOT}release/{mbid}?fmt=json&inc=recordings") or {}, form)
            if not sided:
                continue
            order, missing = _match(sided, tracks)
            score = len(order) - len(missing)
            if score >= 0 and order and (best is None or score > best[0]):
                best = score, {"form": form, "year": year, "first": year <= first + 1, "order": order, "missing": missing}
            if not missing:
                break
        if best:
            choices.append(best[1])
    return choices


def cover_urls(mbid, group_mbid):
    return [f"{COVERS}{kind}/{number}/front-500"
            for kind, number in (("release", mbid), ("release-group", group_mbid)) if number]
