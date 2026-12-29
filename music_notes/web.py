"""外部への問い合わせ。決まった送り先だけに使う。"""

import json
import urllib.error
import urllib.request

# MusicBrainz の決まりで、アプリの連絡先を付ける。使っている人の名前や連絡先は送らない
USER_AGENT = "music-notes/0.1.0 ( https://github.com/tobiishundei/music-notes )"
MAX_BYTES = 15_000_000


class Busy(Exception):
    """相手が混んでいる。待てば取れる。"""


class Offline(Exception):
    """つながらない。"""


class Refused(Exception):
    """待っても取れない返事。"""


def fetch(url):
    """返事をそのまま bytes で返す。登録がなければ None。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            body = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 404:
            return None
        if error.code == 429 or error.code >= 500:
            raise Busy(str(error.code)) from error
        raise Refused(str(error.code)) from error
    except Exception as error:  # 時間切れ、途中で切れた返事など
        raise Offline(repr(error)) from error
    if len(body) > MAX_BYTES:
        raise Refused("too large")
    return body


def read_json(body):
    try:
        return None if body is None else json.loads(body)
    except ValueError as error:
        raise Refused("unreadable answer") from error
