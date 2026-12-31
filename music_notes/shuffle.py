"""シャッフル。曲、LP の片面、アルバムのどれかをかたまりにして混ぜ、時間に合わせて選ぶ。"""

import random
from collections import Counter

UNITS = ("track", "side", "album")
UNKNOWN = 240  # 長さが分からない曲は、4分とみなす
SLACK = {"track": 5, "side": 60, "album": 120}  # 最後の1つを選ぶとき、この秒数の差なら同じとみなす


def seconds(chunk):
    return sum(track["length"] or UNKNOWN for track in chunk["tracks"])


def _chunk(tracks, side=""):
    return {"album": tracks[0]["album_id"], "artist": tracks[0]["album_artist"], "side": side, "tracks": tracks}


def chunks(tracks, wanted, unit, bonus):
    """tracks は全曲を今の曲順で、wanted は選んだ範囲の曲の番号。面とアルバムは、範囲の曲を含むものをまるごと使う。"""
    playable = [t for t in tracks if t["link"] and (bonus or t["side"] != "+")]
    if unit == "track":
        songs = {}
        for track in playable:
            if track["id"] in wanted:
                songs.setdefault(track["link"], track)  # 2枚のアルバムにある同じ曲は、1回だけ
        return [{**_chunk([t]), "artist": t["artist"] or t["album_artist"]} for t in songs.values()]
    albums, found = {}, []
    for track in playable:
        albums.setdefault(track["album_id"], []).append(track)
    for own in albums.values():
        if any(t["side"] for t in own):
            # 面の情報があれば、初めて出たときの曲順にする。ボーナスは最後
            own.sort(key=lambda t: (t["side"] in ("+", ""), t["spot"] is None, t["spot"] or 0))
        groups = {}
        for track in own:
            groups.setdefault(track["side"] if unit == "side" else "", []).append(track)
        found += [_chunk(group, side) for side, group in groups.items() if any(t["id"] in wanted for t in group)]
    return found


def _pick(some, unit, limit, rng):
    """時間に収まる分を選ぶ。たくさんあるアーティストばかりにならないよう、少ない人を少し優先する。"""
    many = Counter(chunk["artist"] for chunk in some)
    order = sorted(some, key=lambda c: rng.random() ** (many[c["artist"]] ** .5), reverse=True)
    picked, left = [], limit
    while order and seconds(order[0]) <= left:
        picked.append(order.pop(0))
        left -= seconds(picked[-1])
    if not order:
        return picked
    # 残りの時間に一番近いものを足す。最後の1つを入れ替えるほうが合うなら、そうする
    ways = [(left, picked)] if picked else []
    for kept, room in ((picked, left), (picked[:-1], left + seconds(picked[-1]) if picked else left)):
        near = min(abs(room - seconds(chunk)) for chunk in order)
        close = [chunk for chunk in order if abs(room - seconds(chunk)) <= near + SLACK[unit]]
        ways.append((near, [*kept, rng.choice(close)]))
    return min(ways, key=lambda way: way[0])[1]


def _spread(some, rng):
    """混ぜたうえで、同じアーティストやアルバムがなるべく続かないように並べる。"""
    rest, done = rng.sample(some, len(some)), []
    many = Counter(chunk["artist"] for chunk in rest)
    while rest:
        last = done[-1] if done else {"artist": None, "album": None}
        top, count = many.most_common(1)[0]
        # 残りの半分を超える人は、後で続いてしまわないように先に出す
        tests = [lambda c: c["artist"] == top] if count * 2 > len(rest) and top != last["artist"] else []
        tests += [lambda c: c["artist"] != last["artist"], lambda c: c["album"] != last["album"], lambda c: True]
        at = next(i for test in tests for i, chunk in enumerate(rest) if test(chunk))
        done.append(rest.pop(at))
        many[done[-1]["artist"]] -= 1
    return done


def make(tracks, wanted, unit, limit=None, bonus=False, lp=False, rng=random):
    """limit は秒。None なら全部を混ぜる。lp なら、面の単位では LP の面だけを使う。"""
    some = chunks(tracks, set(wanted), unit, bonus)
    if lp and unit == "side":
        some = [chunk for chunk in some if chunk["side"].isalpha()]
    return _spread(_pick(some, unit, limit, rng) if limit else some, rng)
