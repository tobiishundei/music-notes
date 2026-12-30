# music-notes

Spotify で聴いている曲を、mp3 のタグを管理していた頃のように、表で眺めて整理する Linux 用アプリです。

- アルバムの URL を貼ると、曲名、アーティスト、作曲者、年、長さ、ジャケットなどを自動で入れます
- 列ごとの並べ替え、検索、絞り込み、★評価、ジャンル、コメント
- 表とジャケットの一覧を切り替えられます
- 曲名を押すとその曲を、ジャケットを押すとアルバムを Spotify で再生します
- プレイリストを作り、曲の URL をまとめて Spotify に貼れます

> Spotify の公式アプリではなく、Spotify とは関係ありません。音楽の再生には Spotify アプリが必要です。

## 動作環境

Ubuntu（GNOME、Wayland）、Spotify 1.2.95 の Snap 版、Google Chrome で確かめています。ほかの環境では確かめていません。

- Linux（systemd があるもの）
- [uv](https://docs.astral.sh/uv/getting-started/installation/)（必要な Python も uv が用意します）
- Spotify アプリ。Ubuntu のアプリセンターから入る Snap 版がおすすめです（Flatpak 版は、下の「Spotify の種類」を見てください）

## インストール

```bash
git clone https://github.com/tobiishundei/music-notes.git
cd music-notes
./install.sh
```

アプリ一覧に music-notes が出ます。押すとブラウザで画面が開きます。フォルダーを移したときは、もう一度 `./install.sh` を実行してください。

端末から起動するとき:

```bash
uv run --no-dev python -m music_notes
```

終わるときは、画面右下の「終了」を押します。

- 更新: アプリを終了し、`git pull` のあとで `./install.sh`
- アイコンの削除: `./install.sh --remove`（音楽データは残ります）

## 使い方

### アルバムを入れる

Spotify でアルバムの「共有」からリンクをコピーし、上の欄に貼って「追加」を押します。よく似た盤が複数あるときは、候補から選びます。

### 曲の URL を入れる

- まとめて入れる: Spotify アプリでアルバムの曲を1つ押し、Ctrl+A で全曲を選び、Ctrl+C でコピーします。music-notes でアルバム名を押し、開いた画面の入力欄に Ctrl+V で貼ります。
- 自動: music-notes の起動中に Spotify アプリで再生すると、アルバム名、番号、曲名が合う曲に URL が付きます。すでにある URL は変えません。

### 再生と編集

- 曲名を押すと、起動中の Spotify でその曲を再生します。
- ジャケットを押すと、アルバムを再生します。Spotify のシャッフルはオフにしてください。
- アルバム名か「編集」を押すと、編集画面が開きます。

Spotify が起動していなければ、リンクとして開きます。

### ジャケットの一覧と絞り込み

- 「ジャケットで見る」を押すと、アルバムが並びます。「○曲を見る」を押すと、そのアルバムの曲だけを表で見られます。
- 「絞り込み」を押すと、評価、年代、ジャンルで絞れます。ジャケットの一覧では、条件に合う曲が1曲でもあるアルバムが出ます。
- ジャンルを2つ以上付けるときは、`hard bop, modal` のように「,」で区切ります。

### プレイリスト

1. 「曲を選ぶ」を押すと、表の左端にチェックが出ます。曲を選び（Shift を押しながらで、間もまとめて）、「入れる」を押します。
2. 上の「すべての曲」の欄から、プレイリストを開きます。曲順は、行のドラッグか「上へ」「下へ」で変えます。「上へ」「下へ」と「リストから外す」は、「曲を選ぶ」で曲を選ぶと出ます。
3. 「URL をコピー」を押し、Spotify でプレイリストを開いて Ctrl+V を押します。

Spotify のプレイリストとは連動しません。曲の URL がない曲は渡せません。

曲の URL を Spotify へドラッグすると Spotify が落ちることがあるので、ドラッグでは渡せないようにしています。

## Spotify の種類

Snap 版なら、そのままコピーと貼り付けができます。

Flatpak 版は、初めの Wayland 方式では曲のコピーと貼り付けが効きません。曲の URL の取り込みは、Spotify から入力欄へのドラッグでできます。次の設定で、いつものアイコンから X11 方式で開くと、コピーと貼り付けができるようになり、ドラッグはできなくなります。解除は最後に `--remove` を付けます。

```bash
uv run --no-dev python scripts/spotify_x11.py
```

両方入っているとき、Spotify のリンクを Snap 版で開くようにする:

```bash
xdg-mime default spotify_spotify.desktop x-scheme-handler/spotify
```

## データと通信

- 音楽データは `~/.local/share/music-notes/library.db` に保存します（ジャケットの画像も、この1ファイルに入ります）。
- 控えは同じ場所の `backups/` です。起動した日に1日1回作り、新しい7つを残します。戻すときは、アプリを終了し、控えを `library.db` という名前で上書きします。
- 画面は自分のパソコンの中だけで動き、ほかのパソコンからは開けません。
- 外部に問い合わせるのは、アルバムを入れるときとジャケットを探すときです。送り先は MusicBrainz、Cover Art Archive（Internet Archive）、Spotify（アルバム名の確認）で、アルバムの URL や名前を送ります。評価、コメント、プレイリストは送りません。
- 再生中の曲は、Spotify アプリがパソコンの中に公開している情報（MPRIS）から読みます。Spotify のアカウントや Web API は使いません。

## 開発

```bash
uv run pytest -q
```

テストは外部に接続せず、実際の音楽データにも触れません。

## データの出典と権利

- 曲やアルバムの情報は [MusicBrainz](https://musicbrainz.org/) から取得します。基本の情報は CC0、ジャンルなどの補足情報は [CC BY-NC-SA 3.0](https://creativecommons.org/licenses/by-nc-sa/3.0/)（非商用）です。
- ジャケットは [Cover Art Archive](https://coverartarchive.org/) から取得します。画像の権利は、それぞれの権利者にあります。
- Spotify は Spotify AB の商標です。

このリポジトリには、曲の情報やジャケットの画像は含まれていません。取得したデータを使うときは、それぞれの条件に従ってください。

## ライセンス

プログラムは [MIT License](LICENSE) です。
