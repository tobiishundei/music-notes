"""Spotify の URL の読み取り。API は使わない。"""

import re
from urllib.parse import quote

_ID = r"([A-Za-z0-9]{22})(?![A-Za-z0-9])"
_WEB = r"(?:https?://)?open\.spotify\.com/(?:intl-[a-z-]+/)?"
_ALBUM = re.compile(rf"(?:spotify:album:|{_WEB}album/){_ID}")
_TRACK = re.compile(rf"(?:spotify:track:|{_WEB}track/){_ID}")


def album_url(text):
    """追跡用の文字を除いたアルバムの URL。アルバムでなければ None。"""
    match = _ALBUM.match(text.strip())
    return f"https://open.spotify.com/album/{match[1]}" if match else None


def track_urls(text):
    """文中の曲の URL を、書かれた順にすべて返す。"""
    return [f"https://open.spotify.com/track/{found}" for found in _TRACK.findall(text)]


def album_name(url, get):
    """公式の oEmbed で分かるのは、アルバム名だけ。"""
    return ((get(f"https://open.spotify.com/oembed?url={quote(url, safe='')}") or {}).get("title") or "").strip()
