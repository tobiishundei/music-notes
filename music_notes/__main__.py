"""起動: uv run python -m music_notes"""

import argparse
import subprocess
import sys
import threading
import urllib.request
import webbrowser
from pathlib import Path

from werkzeug.serving import WSGIRequestHandler, make_server

from . import db
from .app import APP_ID, HOST, create_app
from .listening import Listener, play
from .worker import Worker

PORT = 47810


class Quiet(WSGIRequestHandler):
    """画面の定期的な確認で端末が埋まらないよう、失敗だけを書き出す。"""

    def log_request(self, code="-", size="-"):
        if str(code).startswith("5"):
            super().log_request(code, size)


def tell(text):
    """端末がないとき（アイコンからの起動）は、失敗をデスクトップの通知で知らせる。"""
    if not (sys.stderr and sys.stderr.isatty()):
        try:
            subprocess.run(["notify-send", "--app-name=music-notes", "music-notes を起動できません", text], timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def running(url):
    try:
        with urllib.request.urlopen(url + "ping", timeout=2) as response:
            return response.read(100) == APP_ID.encode()
    except OSError:
        return False


def main():
    options = argparse.ArgumentParser(prog="music_notes")
    options.add_argument("--data", type=Path, default=db.default_path(), help="データのファイル")
    options.add_argument("--port", type=int, default=PORT)
    options.add_argument("--no-browser", action="store_true", help="ブラウザを開かない")
    options = options.parse_args()
    url = f"http://{HOST}:{options.port}/"

    def show():
        if not options.no_browser:
            webbrowser.open(url)

    if running(url):
        print(f"もう起動しています: {url}")
        return show()
    db.prepare(options.data)
    db.back_up(options.data)
    worker, listener = Worker(options.data), Listener(options.data)
    try:
        # 終了の返事を画面へ送り終えてから止める
        app = create_app(options.data, options.port, worker.wake, listener,
                         lambda: threading.Timer(0.5, server.shutdown).start(), play)
        server = make_server(HOST, options.port, app, threaded=True, request_handler=Quiet)
    except (OSError, SystemExit):
        sys.exit(f"ポート {options.port} を使えません。--port で別の番号を指定してください。")
    worker.start()
    listener.start()
    print(f"music-notes: {url}\nデータ: {options.data}\n終わるときは、画面の「終了」か、ここで Ctrl+C を押してください。", flush=True)
    show()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop()
        listener.stop()
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except SystemExit as error:
        if isinstance(error.code, str):
            tell(error.code)
        raise
    except Exception as error:
        tell(str(error) or repr(error))
        raise
