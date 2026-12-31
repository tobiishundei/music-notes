"use strict";
const $ = (id) => document.getElementById(id);
const dialog = $("dialog");
let albums = new Map(), tracks = [], opened = null, timer = null;
// view は表示中のプレイリストの番号（0 はすべての曲）、picked は選んだ曲の番号
let settings = {}, sideCounts = null;
let playlists = [], canList = false, picking = false, view = 0, picked = new Set(), shown = [], lastPick = null, dragged = null;

// 部品を作る。文字は必ず文字として入れるので、曲名に記号があっても安全
function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name.startsWith("on")) node.addEventListener(name.slice(2), value);
    else if (name in node && name !== "list") node[name] = value;
    else node.setAttribute(name, value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

async function call(method, url, data) {
  const raw = data instanceof Blob;
  let response;
  try {
    response = await fetch(url, { method, body: raw ? data : data && JSON.stringify(data),
      headers: data && !raw ? { "Content-Type": "application/json" } : {} });
  } catch {
    throw new Error("アプリにつながりません。起動しているか確かめてください。");
  }
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw Object.assign(new Error(answer.error || `うまくいきませんでした（${response.status}）`), answer);
  return answer;
}

function say(text = "") { $("message").textContent = text; $("message").hidden = !text; }

// 一覧
const collator = new Intl.Collator("ja", { numeric: true, sensitivity: "base" });
const fold = (text) => text.normalize("NFKC").toLowerCase();
const COLUMNS = [
  ["pick", ""], ["cover", ""], ["title", "曲名"], ["artist", "アーティスト"], ["album", "アルバム"], ["number", "番号"],
  ["year", "年"], ["genre", "ジャンル"], ["length", "長さ"], ["met-on", "知った日"], ["met-by", "きっかけ"], ["rating", "評価"], ["edit", ""]];
const VALUES = {
  title: (t) => t.title, artist: (t) => t.shownArtist, album: (t) => t.album.title,
  number: (t) => t.disc * 1000 + t.position, year: (t) => t.year, genre: (t) => t.genre,
  length: (t) => t.length, rating: (t) => t.rating || null,
  "met-on": (t) => t.met_on, "met-by": (t) => t.met_by };
let sort = { key: "", down: false };
try { sort = { ...sort, ...JSON.parse(localStorage.getItem("sort")) }; } catch { /* 初回 */ }
if (!(sort.key in VALUES)) sort = { key: "", down: false };
let listSort = { key: "", down: false };  // プレイリストは、開くたびに決めた曲順で見せる

function clock(seconds) {
  if (!seconds) return "";
  const two = (n) => String(n).padStart(2, "0"), hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  return hours ? `${hours}:${two(minutes)}:${two(seconds % 60)}` : `${minutes}:${two(seconds % 60)}`;
}

const day = (text) => (text || "").replaceAll("-", "/");
// 知った日ときっかけの列は、1曲でも入れてあるときだけ出す
let showMet = false;
const hasColumn = (key) => key === "pick" ? picking : key.startsWith("met-") ? showMet : true;

const appLink = (url) => url.replace(/^https:\/\/open\.spotify\.com\/(album|track)\/(\w+)$/, "spotify:$1:$2");

function art(album) {
  return album.has_cover
    ? h("img", { className: "art", src: `/covers/${album.id}?v=${album.cover_version}`, alt: "", loading: "lazy" })
    : h("span", { className: "art" });
}

function stars(track) {
  const box = h("span", { className: "stars" });
  for (let n = 1; n <= 5; n++) {
    box.append(h("button", { type: "button", className: n <= track.rating ? "on" : "", textContent: "★",
      ariaLabel: `${track.title} の評価を ${n} にする`, title: n === track.rating ? "もう一度押すと消えます" : "",
      onclick: async () => {
        const rating = n === track.rating ? 0 : n;
        try {
          await call("PATCH", `/api/tracks/${track.id}`, { rating });
          track.rating = rating;
          box.replaceWith(stars(track));
        } catch (error) { say(error.message); }
      } }));
  }
  return box;
}

// 起動中の Spotify には再生を頼む。起動していなければ、リンクとして開く
async function playLink(event, kind, { id, link }) {
  if (event.ctrlKey || event.shiftKey || event.metaKey) return;
  event.preventDefault();
  const { played } = await call("POST", `/api/${kind}/${id}/play`, {}).catch(() => ({}));
  if (!played) location.href = appLink(link);
}

function coverButton(album) {
  return h("button", { type: "button", className: album.link ? "plain play" : "plain", ariaLabel: `${album.title} を${album.link ? "再生" : "開く"}`,
    title: album.link ? `${album.title} — Spotify で最初から再生` : `${album.title} — アルバムの URL がないので、編集画面を開きます`,
    onclick: (event) => album.link ? playLink(event, "albums", album) : openAlbum(album.id) }, art(album));
}

function line(track) {
  const album = track.album, link = track.link || album.link;
  const cell = (name, ...inside) => h("td", { className: name }, ...inside);
  return h("tr", canMove() ? dragProps(track) : {},
    picking && cell("pick", h("input", { type: "checkbox", checked: picked.has(track.id), ariaLabel: `${track.title} を選ぶ`, onclick: (event) => pick(track.id, event) })),
    cell("cover", coverButton(album)),
    cell("title", link ? h("a", { href: appLink(link), draggable: false, textContent: track.title, onclick: (event) => track.link && playLink(event, "tracks", track),
      title: track.link ? `${track.title} — Spotify で再生` : `${track.title} — 曲の URL がないので、アルバムを開きます` }) : track.title),
    cell("artist", track.shownArtist),
    cell("album", h("button", { type: "button", className: "plain", textContent: album.title, title: `${album.title} — 編集画面を開く`, onclick: () => openAlbum(album.id) })),
    cell("number", track.discs > 1 ? `${track.disc}-${track.position}` : String(track.position)),
    cell("year", String(track.year ?? "")), cell("genre", track.genre), cell("length", clock(track.length)),
    showMet && [h("td", { className: "met-on" }, day(track.met_on)), h("td", { className: "met-by", title: track.met_by || "" }, track.met_by)],
    cell("rating", stars(track)),
    cell("edit", h("button", { type: "button", textContent: "編集", ariaLabel: `${track.title} を編集`, onclick: () => openTrack(track.id) })));
}

const searchWords = () => fold($("search").value).split(/\s+/).filter(Boolean);
const current = () => playlists.find((list) => list.id === view);
const inList = (list) => {
  const byId = new Map(tracks.map((track) => [track.id, track]));
  return list.tracks.map((id) => byId.get(id)).filter(Boolean);
};

// 絞り込み。空の条件は「すべて」。only は1枚のアルバムだけを見るときの番号
const NO_FILTER = { rating: "", decade: "", genre: "", only: 0 };
let filter = { ...NO_FILTER }, filtering = false;
const genresOf = (track) => track.genre.split(/[,;、；]/).map((name) => name.trim()).filter(Boolean);
const TESTS = {
  rating: (track, want) => want === "none" ? !track.rating : track.rating >= Number(want),
  decade: (track, want) => want === "none" ? !track.year : Math.floor(track.year / 10) * 10 === Number(want),
  genre: (track, want) => want === "none" ? !genresOf(track).length : genresOf(track).some((name) => fold(name) === want),
  only: (track, want) => track.album_id === want };
const filtered = () => Object.values(filter).some(Boolean);
const passes = (track) => Object.entries(filter).every(([name, want]) => !want || TESTS[name](track, want));
const narrowed = () => searchWords().length > 0 || filtered();
const base = () => current() ? inList(current()) : tracks;

function filterBox(name, label, options) {
  // 選んだ条件に合う曲がなくなっても、選択が勝手に外れないようにする
  if (filter[name] && !options.some(([value]) => value === filter[name])) options.push([filter[name], filter[name]]);
  const box = h("select", { "data-filter": name, onchange: () => { filter[name] = box.value; draw(); $("filters").querySelector(`[data-filter=${name}]`)?.focus(); } },
    h("option", { value: "" }, "すべて"), options.map(([value, text]) => h("option", { value }, text)));
  box.value = filter[name];
  return h("label", {}, label, box);
}

function counted(some, keys) {
  const counts = new Map();
  for (const track of some) for (const [key, text] of keys(track)) counts.set(key, { text, count: (counts.get(key)?.count || 0) + 1 });
  return [...counts].map(([key, { text, count }]) => [key, `${text}（${count}）`]);
}

const decades = (some) => counted(some, (t) => t.year ? [[String(Math.floor(t.year / 10) * 10), `${Math.floor(t.year / 10) * 10}年代`]] : []).sort(([a], [b]) => a - b);
const genres = (some) => counted(some, (t) => [...new Map(genresOf(t).map((name) => [fold(name), name]))]).sort(([a], [b]) => collator.compare(a, b));

function drawFilters() {
  const some = base(), on = filtered();
  filterButton.hidden = !tracks.length;
  filterButton.ariaExpanded = String(filtering);
  filterButton.classList.toggle("primary", on);
  $("filters").hidden = !filtering && !on;
  if ($("filters").hidden) return;
  const none = (test) => some.some(test) ? [["none", `なし（${some.filter(test).length}）`]] : [];
  $("filters").replaceChildren(...[
    filterBox("rating", "評価", [...[5, 4, 3, 2, 1].map((n) => [String(n), n === 5 ? "★5" : `★${n} 以上`]), ...none((t) => !t.rating)]),
    filterBox("decade", "年代", [...decades(some), ...none((t) => !t.year)]),
    filterBox("genre", "ジャンル", [...genres(some), ...none((t) => !genresOf(t).length)]),
    filter.only > 0 && h("span", {}, `アルバム：${albums.get(filter.only)?.title ?? ""}`),
    h("button", { type: "button", textContent: on ? "絞り込みを解除" : "閉じる", onclick: () => { filter = { ...NO_FILTER }; filtering = false; draw(); filterButton.focus(); } })].filter(Boolean));
}

// ジャケットの一覧。プレイリストと、曲を選ぶ間は、いつも表にする
const SHELF_SORTS = { "": ["追加した順"], title: ["アルバム名順", (a) => a.title], artist: ["アーティスト順", (a) => a.artist], year: ["年の順", (a) => a.year] };
let shelfOn = localStorage.getItem("shelf") === "1", shelfSort = localStorage.getItem("shelfSort") || "";
if (!(shelfSort in SHELF_SORTS)) shelfSort = "";
const onShelf = () => shelfOn && !view && !picking && !filter.only;

function card(album) {
  return h("article", { className: "card" }, coverButton(album),
    h("button", { type: "button", className: "plain name", textContent: album.title, title: `${album.title} — 編集画面を開く`, onclick: () => openAlbum(album.id) }),
    h("span", { className: "soft", title: album.artist }, album.artist),
    h("span", { className: "soft" }, album.year ? `${album.year}・` : "", h("button", { type: "button", className: "plain songs", textContent: `${album.count} 曲を見る`,
      ariaLabel: `${album.title} の ${album.count} 曲を表で見る`, onclick: () => { filter.only = album.id; draw(); $("songs").closest("main").scrollTop = 0; } })));
}

// 1枚のアルバムを曲順で見ているとき、面が変わる所の線に色を付ける
function markSides(rows, sort) {
  if (!settings.sides || !filter.only || !["", "number"].includes(sort.key) || sort.down) return;
  shown.slice(1).forEach((track, i) => {
    const side = shown[i].side;
    if (side !== track.side) rows[i].classList.add(side === "+" || track.side === "+" ? "bonus-line" : "side-line");
  });
}

function drawShelf() {
  const on = onShelf();
  shelfButton.hidden = !tracks.length || view > 0 || picking;
  shelfButton.textContent = on ? "表で見る" : "ジャケットで見る";
  shelfOrder.hidden = !on;
  shelf.hidden = !on || !shown.length;
  if (!on) return shelf.replaceChildren();
  const found = new Set(shown.map((track) => track.album_id)), years = new Map(), counts = new Map();
  for (const track of tracks) {
    counts.set(track.album_id, (counts.get(track.album_id) || 0) + 1);
    if (track.year) years.set(track.album_id, Math.max(years.get(track.album_id) || 0, track.year));
  }
  const cards = [...albums.values()].filter((album) => found.has(album.id)).map((album) => ({ ...album, year: years.get(album.id), count: counts.get(album.id) }));
  const value = SHELF_SORTS[shelfSort][1];
  if (value) cards.sort((a, b) => {
    const x = value(a) || "", y = value(b) || "";
    if (!x || !y) return !x - !y;
    return (typeof x === "number" ? x - y : collator.compare(x, y)) || (a.year || 9999) - (b.year || 9999);
  });
  shelf.replaceChildren(...cards.map(card));
}

function draw() {
  const words = searchWords(), list = current(), sort = currentSort();
  if (filter.only && !albums.has(filter.only)) filter.only = 0;
  shown = base().filter((track) => words.every((word) => track.text.includes(word)) && passes(track));
  if (sort.key) {
    const value = VALUES[sort.key], turn = sort.down ? -1 : 1;
    shown.sort((a, b) => {
      const x = value(a) ?? "", y = value(b) ?? "";
      if (x === "" || y === "") return (x === "") - (y === "");  // 空欄はいつも最後
      return turn * (typeof x === "number" ? x - y : collator.compare(x, y));
    });
  }
  showMet = tracks.some((track) => track.met_on || track.met_by);
  $("songs").classList.toggle("met", showMet);
  const rows = shown.map(line);
  markSides(rows, sort);
  $("songs").tBodies[0].replaceChildren(...rows);
  $("songs").tHead.rows[0].replaceChildren(...COLUMNS.filter(([key]) => hasColumn(key)).map(([key, name]) => {
    if (key === "pick") return h("th", { className: key, scope: "col" }, h("input", { type: "checkbox", id: "pick-all", ariaLabel: "表示中の曲をすべて選ぶ",
      onclick: (event) => { for (const track of shown) event.target.checked ? picked.add(track.id) : picked.delete(track.id); draw(); } }));
    const on = key === sort.key;
    return h("th", { className: key, scope: "col", ariaSort: on ? (sort.down ? "descending" : "ascending") : "none" },
      name && h("button", { type: "button", textContent: name + (on ? (sort.down ? " ▼" : " ▲") : ""), onclick: () => {
        // 1回目は昇順、2回目は降順、3回目で追加順に戻る
        setSort(!on ? { key, down: false } : !sort.down ? { key, down: true } : { key: "", down: false });
        draw();
      } }));
  }));
  $("songs").hidden = !shown.length || onShelf();
  $("empty").hidden = shown.length > 0;
  $("empty").textContent = list && !list.tracks.length ? "まだ曲がありません。「すべての曲」に戻り、「曲を選ぶ」から入れてください。" : tracks.length ? "見つかりませんでした。"
    : "Spotify でアルバムを開き、「共有」からリンクをコピーして、上の欄に貼ってください。曲名、年、ジャケットなどを自動で入れます。";
  const seconds = shown.reduce((sum, track) => sum + (track.length || 0), 0);
  $("total").textContent = `${shown.length} 曲・${new Set(shown.map((t) => t.album_id)).size} 枚・${Math.floor(seconds / 3600)} 時間 ${Math.floor(seconds / 60) % 60} 分`;
  drawFilters();
  drawShelf();
  drawPlaylist();
  drawPicked();
}

// プレイリスト
const currentSort = () => view ? listSort : sort;
function setSort(next) {
  if (view) listSort = next;
  else { sort = next; localStorage.setItem("sort", JSON.stringify(sort)); }
}

function pick(id, event) {
  const on = event.target.checked, ids = shown.map((track) => track.id);
  const from = event.shiftKey ? ids.indexOf(lastPick) : -1, to = ids.indexOf(id);
  const range = from < 0 ? [id] : ids.slice(Math.min(from, to), Math.max(from, to) + 1);  // Shift で間もまとめて
  for (const one of range) on ? picked.add(one) : picked.delete(one);
  lastPick = id;
  if (range.length > 1) draw(); else drawPicked();
}

const links = (some) => some.map((track) => track.link).filter(Boolean);
const canMove = () => view && !listSort.key && !narrowed();
async function arrange(ids) {
  try { await call("PATCH", `/api/playlists/${view}`, { tracks: ids }); await load(); } catch (error) { say(error.message); }
}

// 選んだ曲を、1つ上か下へまとめて動かす
function shift(step) {
  const ids = [...current().tracks];
  if (step > 0) ids.reverse();
  for (let i = 1; i < ids.length; i++) {
    if (picked.has(ids[i]) && !picked.has(ids[i - 1])) [ids[i - 1], ids[i]] = [ids[i], ids[i - 1]];
  }
  if (step > 0) ids.reverse();
  return arrange(ids);
}

function dragProps(track) {
  const clear = (event) => event.currentTarget.classList.remove("before", "after");
  const lower = (event) => { const box = event.currentTarget.getBoundingClientRect(); return event.clientY > box.top + box.height / 2; };
  return { draggable: true,
    ondragstart: (event) => {
      dragged = picked.has(track.id) ? shown.map((one) => one.id).filter((id) => picked.has(id)) : [track.id];
      // URL は持たせない。曲の URL を Spotify へドラッグすると、Spotify（Linux 版 1.2.95）が落ちる
      event.dataTransfer.clearData();
      event.dataTransfer.setData("application/x-music-notes", "");
      event.dataTransfer.effectAllowed = "move";
    },
    ondragend: () => { dragged = null; },
    ondragover: (event) => {
      if (!dragged || !canMove()) return;
      event.preventDefault();
      clear(event);
      event.currentTarget.classList.add(lower(event) ? "after" : "before");
    },
    ondragleave: clear,
    ondrop: (event) => {
      clear(event);
      if (!dragged || !canMove() || dragged.includes(track.id)) return;
      event.preventDefault();
      const rest = current().tracks.filter((id) => !dragged.includes(id));
      rest.splice(rest.indexOf(track.id) + (lower(event) ? 1 : 0), 0, ...dragged);
      arrange(rest);
    } };
}

function askName(title, name, button, work) {
  const problem = note();
  opened = null;
  show(h("form", { onsubmit: action(problem, async (event) => { await work(read(event.target).name); dialog.close(); await load(); }) },
    h("h2", {}, title), h("div", { className: "fields" }, field("name", "名前", name, { wide: true, required: true, maxLength: 200 })),
    problem, h("div", { className: "row" }, h("button", { className: "primary", textContent: button }), closer())));
}

function drawPicked() {
  if (!canList) return;
  const all = $("pick-all"), count = shown.filter((track) => picked.has(track.id)).length;
  if (all) { all.checked = count > 0 && count === shown.length; all.indeterminate = count > 0 && count < shown.length; }
  picker.hidden = picking || !tracks.length || onShelf();
  $("picked").hidden = !picking;
  const stop = h("button", { type: "button", textContent: "やめる", onclick: () => { stopPicking(); draw(); } });
  if (!picked.size) return $("picked").replaceChildren(h("span", {}, "左のチェックで曲を選んでください。Shift を押しながらだと、間の曲もまとめて選べます。"), stop);
  const others = playlists.filter((list) => list.id !== view);
  const target = h("select", { ariaLabel: "入れるプレイリスト" }, others.map((list) => h("option", { value: list.id }, list.name)), h("option", { value: "" }, "新しいプレイリスト…"));
  const before = $("picked").querySelector("select")?.value;
  if (before !== undefined && [...target.options].some((option) => option.value === before)) target.value = before;
  // 表の並び順で入れる。検索で隠れている曲は、その後ろに続ける
  const chosen = () => { const ids = shown.map((t) => t.id).filter((id) => picked.has(id)); return [...ids, ...[...picked].filter((id) => !ids.includes(id))]; };
  const member = current()?.tracks.some((id) => picked.has(id));
  $("picked").replaceChildren(...[
    h("span", {}, `${picked.size} 曲を選択中${picked.size > count ? `（うち ${picked.size - count} 曲は、今の表示にありません）` : ""}`), target,
    h("button", { type: "button", className: "primary", textContent: "入れる", onclick: async () => {
      if (!target.value) return askName("新しいプレイリスト", "", "作る", async (name) => {
        const { id } = await call("POST", "/api/playlists", { name, tracks: chosen() });
        go(id);
      });
      try {
        const wanted = picked.size, { added } = await call("POST", `/api/playlists/${target.value}/tracks`, { tracks: chosen() });
        const name = target.selectedOptions[0].textContent;
        stopPicking();
        await load();
        say(`「${name}」に ${added} 曲を入れました。${added < wanted ? `${wanted - added} 曲は、もう入っています。` : ""}`);
      } catch (error) { say(error.message); }
    } }),
    member && h("button", { type: "button", textContent: "▲ 上へ", disabled: !canMove(), onclick: () => shift(-1) }),
    member && h("button", { type: "button", textContent: "▼ 下へ", disabled: !canMove(), onclick: () => shift(1) }),
    member && h("button", { type: "button", textContent: "リストから外す", onclick: () => { const ids = current().tracks.filter((id) => !picked.has(id)); stopPicking(); arrange(ids); } }),
    stop].filter(Boolean));
}

// チェックの列は、曲を選ぶ間だけ出す
const picker = h("button", { type: "button", hidden: true, textContent: "曲を選ぶ", onclick: () => { picking = true; say(); draw(); } });
const mixer = h("button", { type: "button", hidden: true, textContent: "シャッフル", onclick: () => openMixer() });
const filterButton = h("button", { type: "button", hidden: true, textContent: "絞り込み", onclick: () => {
  if (filtered()) return $("filters").querySelector("select").focus();
  filtering = !filtering;
  draw();
} });
const shelfButton = h("button", { type: "button", hidden: true, onclick: () => {
  shelfOn = !onShelf();
  filter.only = 0;
  localStorage.setItem("shelf", shelfOn ? "1" : "");
  draw();
  $("songs").closest("main").scrollTop = 0;
} });
const shelfOrder = h("select", { hidden: true, ariaLabel: "ジャケットの並び順", onchange: () => { shelfSort = shelfOrder.value; localStorage.setItem("shelfSort", shelfSort); draw(); } },
  Object.entries(SHELF_SORTS).map(([value, [text]]) => h("option", { value }, text)));
shelfOrder.value = shelfSort;
const shelf = h("div", { id: "shelf", hidden: true });
$("songs").after(shelf);
$("songs").closest("main").before(h("section", { id: "filters", ariaLabel: "絞り込み", hidden: true }));
$("search").before(h("div", { className: "tools" }, ...[$("view"), shelfButton, shelfOrder, filterButton, picker, mixer].filter(Boolean)));
function stopPicking() { picking = false; picked.clear(); lastPick = null; }

function go(id) { stopPicking(); view = id; filter = { ...NO_FILTER }; filtering = false; listSort = { key: "", down: false }; say(); }

function drawPlaylist() {
  if (!canList) return;
  $("view").hidden = false;
  $("view").replaceChildren(h("option", { value: 0 }, "すべての曲"), ...playlists.map((list) => h("option", { value: list.id }, `${list.name}（${list.tracks.length}）`)));
  $("view").value = String(view);
  const list = current();
  $("playlist").hidden = !list;
  if (!list) return $("playlist").replaceChildren();
  const some = inList(list), urls = links(some), missing = some.length - urls.length, problem = h("p", { className: "soft", role: "status" });
  problem.textContent = missing ? `${missing} 曲は曲の URL がないので、Spotify へ渡せません：${some.filter((t) => !t.link).slice(0, 5).map((t) => t.title).join("、")}${missing > 5 ? " ほか" : ""}` : "";
  const copy = h("button", { type: "button", className: "primary", textContent: "URL をコピー", disabled: !urls.length, onclick: async () => {
    try { await navigator.clipboard.writeText(urls.join("\n")); problem.textContent = `${urls.length} 曲分をコピーしました。Spotify のプレイリストを開き、Ctrl+V を押してください。${missing ? `（URL のない ${missing} 曲は入っていません）` : ""}`; }
    catch { problem.textContent = "コピーできませんでした。もう一度押してください。"; }
  } });
  $("playlist").replaceChildren(...[h("h1", {}, list.name),
    copy,
    listSort.key && !narrowed() && h("button", { type: "button", textContent: "この並びを曲順にする", onclick: () => { const ids = shown.map((track) => track.id); listSort = { key: "", down: false }; arrange(ids); } }),
    h("button", { type: "button", className: "end", textContent: "名前を変える", onclick: () => askName("名前を変える", list.name, "保存", (name) => call("PATCH", `/api/playlists/${list.id}`, { name })) }),
    remover("プレイリストを削除", problem, async () => { await call("DELETE", `/api/playlists/${list.id}`); go(0); await load(); }),
    problem].filter(Boolean));
}

const STATES = { url: "アルバムを探しています…", search: "アルバムを探しています…", release: "曲目を取得しています…", cover: "ジャケットを取得しています…" };

function drawInbox() {
  const sideNote = (album) => !settings.sides ? "" : album.sides_state === "wait" ? "面の候補を探しています。" : album.sides_state === "found" ? "面の候補があります。" : "";
  const waiting = [...albums.values()].filter((album) => album.waiting || album.state === "choose" || album.fresh);
  $("inbox").hidden = !waiting.length;
  $("inbox").replaceChildren(...waiting.map((album) => {
    const status = STATES[album.state] || (album.state === "choose" ? "確認が必要です" : "追加しました。ジャンルと曲の URL を入れられます。");
    return h("div", { className: "arrival" }, art(album),
      h("p", {}, album.title || album.link, h("br"), h("small", {}, [status, album.problem, album.state === "done" && sideNote(album)].filter(Boolean).join(" "))),
      h("button", { type: "button", className: album.waiting ? "" : "primary", textContent: album.state === "choose" ? "選ぶ" : "開く", onclick: () => openAlbum(album.id) }),
      !album.waiting && album.state === "done" && h("button", { type: "button", textContent: "閉じる", onclick: async () => {
        try { await call("PATCH", `/api/albums/${album.id}`, { fresh: false }); await load(); } catch (error) { say(error.message); }
      } }));
  }));
}

async function load() {
  clearTimeout(timer);
  const data = await call("GET", "/api/library");
  const before = opened && albums.get(opened)?.state;
  albums = new Map(data.albums.map((album) => [album.id, album]));
  const discs = new Map();
  for (const track of data.tracks) discs.set(track.album_id, Math.max(discs.get(track.album_id) || 1, track.disc));
  tracks = data.tracks.map((track) => {
    const album = albums.get(track.album_id), shownArtist = track.artist || album.artist;
    return { ...track, album, shownArtist, discs: discs.get(track.album_id),
      text: fold([track.title, shownArtist, album.title, album.artist, track.composer, track.genre, track.year, track.comment, day(track.met_on), track.met_by].join("\n")) };
  });
  // 古い画面や、起動し直す前のアプリでは、プレイリストを出さない
  canList = Boolean(data.playlists && $("view"));
  playlists = data.playlists || [];
  settings = data.settings || {};
  settingsButton.hidden = !data.settings;
  mixer.hidden = !data.settings || !tracks.length;
  if (!current()) view = 0;
  const alive = new Set(tracks.map((track) => track.id));
  picked = new Set([...picked].filter((id) => alive.has(id)));
  draw();
  drawInbox();
  // 開いているアルバムの取得が進んだときだけ描き直す。入力中の内容は消さない
  if (opened && dialog.open && before !== albums.get(opened)?.state) albums.has(opened) ? openAlbum(opened) : dialog.close();
  if (data.albums.some((album) => album.waiting)) timer = setTimeout(refresh, 2500);
}

async function refresh() {
  try { await load(); say(); } catch (error) { say(error.message); timer = setTimeout(refresh, 5000); }
}

// 小窓
function field(name, label, value, props = {}) {
  const { wide, big, ...rest } = props;
  return h("label", { className: wide ? "wide" : "" }, label, h(big ? "textarea" : "input", { name, value: value ?? "", autocomplete: "off", ...rest }));
}

// 知った日ときっかけ。きっかけは自由に書けて、前に書いたものも候補に出る。起動し直す前のアプリでは出さない
const canMeet = () => tracks.length > 0 && "met_on" in tracks[0];
function metFields(on, by, all = "", mixed = {}) {
  if (!canMeet()) return [];
  const date = field("met_on", `知った日${all}`, on, { placeholder: mixed.met_on ? "曲ごとに違います" : "2026/12/31、2026/12、2026" });
  const today = h("button", { type: "button", textContent: "今日", onclick: () => {
    const now = new Date();
    date.querySelector("input").value = [now.getFullYear(), now.getMonth() + 1, now.getDate()].map((n) => String(n).padStart(2, "0")).join("/");
  } });
  const known = [...new Set(tracks.map((track) => track.met_by).filter(Boolean))].sort(collator.compare);
  return [h("div", { className: "dated" }, date, today),
    field("met_by", `知ったきっかけ${all}`, by, { list: "met-known", placeholder: mixed.met_by ? "曲ごとに違います" : "ラジオ、書籍、カフェの BGM など" }),
    h("datalist", { id: "met-known" }, known.map((value) => h("option", { value })))];
}

function show(...content) {
  dialog.replaceChildren(...content.flat(Infinity).filter(Boolean));
  if (!dialog.open) dialog.showModal();
}

// ボタンを押している間の二重送信を防ぎ、失敗したら理由をその場に出す
function action(place, work) {
  return async (event) => {
    event.preventDefault();
    const button = event.submitter || event.currentTarget;
    place.textContent = "";
    button.disabled = true;
    try { await work(event); } catch (error) { place.textContent = error.message; } finally { button.disabled = false; }
  };
}

function remover(text, place, work) {
  const run = action(place, work);
  const button = h("button", { type: "button", className: "danger end", textContent: text, onclick: (event) => {
    if (button.dataset.sure) return run(event);
    button.dataset.sure = "1";
    button.textContent = "本当に削除する";
  } });
  return button;
}

const closer = () => h("button", { type: "button", textContent: "閉じる", onclick: () => dialog.close() });
const note = () => h("p", { className: "error", role: "alert" });
const read = (form) => Object.fromEntries(new FormData(form));

function openTrack(id) {
  const track = tracks.find((one) => one.id === id), problem = note();
  opened = null;
  show(h("form", { onsubmit: action(problem, async (event) => {
    await call("PATCH", `/api/tracks/${id}`, read(event.target));
    dialog.close();
    await load();
  }) }, h("h2", {}, track.title),
  h("div", { className: "fields" },
    field("title", "曲名", track.title, { wide: true, required: true }),
    field("artist", "アーティスト", track.artist, { placeholder: track.album.artist }), field("composer", "作曲者", track.composer),
    field("genre", "ジャンル", track.genre), field("year", "年", track.year, { inputMode: "numeric" }),
    field("disc", "ディスク番号", track.disc, { inputMode: "numeric" }), field("position", "曲番号", track.position, { inputMode: "numeric" }),
    field("length", "長さ", clock(track.length), { placeholder: "4:05" }), field("link", "Spotify の曲の URL", track.link),
    metFields(day(track.met_on), track.met_by),
    field("comment", "コメント", track.comment, { wide: true, big: true, rows: 3 })),
  problem,
  h("div", { className: "row" }, h("button", { className: "primary", textContent: "保存" }), closer(),
    remover("この曲を削除", problem, async () => { await call("DELETE", `/api/tracks/${id}`); dialog.close(); await load(); }))));
}

async function shrink(file) {
  let picture;
  try { picture = await createImageBitmap(file); } catch { throw new Error("この画像は読めませんでした。"); }
  const scale = Math.min(1, 800 / Math.max(picture.width, picture.height));
  const canvas = h("canvas", { width: Math.max(1, Math.round(picture.width * scale)), height: Math.max(1, Math.round(picture.height * scale)) });
  const pen = canvas.getContext("2d");
  pen.fillStyle = "#fff";
  pen.fillRect(0, 0, canvas.width, canvas.height);
  pen.drawImage(picture, 0, 0, canvas.width, canvas.height);
  return new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.9));
}

async function putCover(file) {
  const id = opened, problem = dialog.querySelector(".drop .error");
  if (!id || !problem) return;
  problem.textContent = "";
  try {
    if (!file) throw new Error("画像が見つかりませんでした。画像そのものをコピーするか、保存してから入れてください。");
    await call("PUT", `/api/albums/${id}/cover`, await shrink(file));
    await load();
    // 入力中の内容を消さないよう、画像だけを差し替える
    dialog.querySelector(".drop .art")?.replaceWith(art(albums.get(id)));
  } catch (error) { problem.textContent = error.message; }
}

function coverBox(album) {
  const problem = note();
  const pick = h("input", { type: "file", accept: "image/*", hidden: true, onchange: () => pick.files[0] && putCover(pick.files[0]) });
  const box = h("div", { className: "drop",
    ondragover: (event) => { event.preventDefault(); box.classList.add("over"); },
    ondragleave: () => box.classList.remove("over"),
    ondrop: (event) => { event.preventDefault(); box.classList.remove("over"); putCover(event.dataTransfer.files[0]); } },
  art(album), h("p", {}, "画像をドラッグするか、コピーして Ctrl+V で貼れます。"),
  h("button", { type: "button", textContent: "画像を選ぶ", onclick: () => pick.click() }), pick,
  album.mbid && album.state === "done" && !album.has_cover && h("button", { type: "button", textContent: "自動で探し直す",
    onclick: action(problem, async () => { await call("POST", `/api/albums/${album.id}/cover/find`, {}); await load(); }) }), problem);
  return box;
}

function chooser(album) {
  const problem = note(), reload = async () => { await load(); if (opened === album.id) openAlbum(album.id); };
  const buttons = album.choices.map((choice) => h("button", { type: "button", className: "choice",
    onclick: action(problem, async () => { await call("POST", `/api/albums/${album.id}/choose`, { mbid: choice.mbid }); await reload(); }) },
  h("span", {}, h("strong", {}, choice.title), h("br"), choice.artist, choice.note && ` — ${choice.note}`),
  h("small", {}, `${choice.tracks} 曲${choice.year ? `・${choice.year}` : ""}`)));
  const rest = buttons.slice(6), more = h("div", { hidden: true }, rest);
  return [h("h2", {}, album.title || "アルバムを探す"), album.problem && h("p", { className: "error" }, album.problem),
    buttons.length > 0 && h("p", {}, "Spotify の曲数と同じものを選んでください。"), problem, buttons.slice(0, 6),
    rest.length > 0 && h("button", { type: "button", textContent: `ほかの候補 ${rest.length} 件`, onclick: (event) => { more.hidden = false; event.target.remove(); } }), more,
    h("h3", {}, "名前で探し直す"),
    h("form", { onsubmit: action(problem, async (event) => { await call("POST", `/api/albums/${album.id}/search`, read(event.target)); await reload(); }) },
      h("div", { className: "fields" }, field("title", "アルバム名", album.title, { required: true }), field("artist", "アーティスト", album.artist)),
      h("div", { className: "row" }, h("button", { textContent: "探す" }))),
    h("h3", {}, "見つからないときは、手で入れる"),
    h("form", { onsubmit: action(problem, async (event) => { await call("POST", `/api/albums/${album.id}/tracks`, read(event.target)); await reload(); }) },
      h("div", { className: "fields" }, field("title", "アルバム名", album.title, { required: true }), field("artist", "アーティスト", album.artist),
        field("titles", "曲名（1行に1曲）", "", { wide: true, big: true, rows: 5, required: true })),
      h("div", { className: "row" }, h("button", { textContent: "この内容で入れる" }))),
    h("div", { className: "row" }, closer(), albumRemover(album, problem))];
}

const albumRemover = (album, problem) => remover("アルバムを削除", problem, async () => {
  await call("DELETE", `/api/albums/${album.id}`);
  dialog.close();
  await load();
});

function openAlbum(id) {
  const album = albums.get(id);
  opened = id;
  if (album.state === "choose") return show(chooser(album));
  if (album.waiting && album.state !== "cover") {
    const problem = note();
    return show(h("h2", {}, album.title || "取り込み中"), h("p", {}, STATES[album.state]), h("p", { className: "soft" }, album.problem),
      h("p", { className: "soft" }, "閉じても、取得は裏で続きます。"), problem, h("div", { className: "row" }, closer(), albumRemover(album, problem)));
  }
  const own = tracks.filter((track) => track.album_id === id).sort((a, b) => a.disc - b.disc || a.position - b.position);
  // 全曲で同じ値ならそれを、違えば空欄にして「曲ごとに違う」と示す
  const shared = Object.fromEntries(["year", "genre", "composer", ...(canMeet() ? ["met_on", "met_by"] : [])].map((name) => {
    const values = new Set(own.map((track) => (name === "met_on" ? day(track[name]) : track[name]) ?? ""));
    return [name, values.size > 1 ? { value: "", mixed: true } : { value: String([...values][0] ?? ""), mixed: false }];
  }));
  const problem = note(), linkProblem = note(), addProblem = note();
  const common = (name, label) => field(name, label, shared[name].value, { placeholder: shared[name].mixed ? "曲ごとに違います" : "" });
  const form = h("form", { onsubmit: action(problem, async () => {
    const data = read(form);
    // 触っていない共通項目は送らない。曲ごとの値を消さないため
    for (const name of Object.keys(shared)) if (data[name] === shared[name].value) delete data[name];
    await call("PATCH", `/api/albums/${id}`, { ...data, fresh: false });
    dialog.close();
    await load();
  }) },
  h("div", { className: "fields" }, field("title", "アルバム名", album.title, { wide: true, required: true }),
    field("artist", "アルバムアーティスト", album.artist, { wide: true }), common("year", "年（全曲）"), common("composer", "作曲者（全曲）"),
    common("genre", "ジャンル（全曲）"), field("link", "Spotify のアルバムの URL", album.link),
    canMeet() && metFields(shared.met_on.value, shared.met_by.value, "（全曲）", { met_on: shared.met_on.mixed, met_by: shared.met_by.mixed })),
  album.genres.length > 0 && h("div", { className: "row" }, h("span", { className: "soft" }, "候補"), album.genres.slice(0, 9).map((genre) =>
    h("button", { type: "button", textContent: genre, onclick: () => { form.elements.genre.value = genre; } }))),
  problem, h("div", { className: "row" }, h("button", { className: "primary", textContent: "保存" }), closer(), albumRemover(album, problem)));

  let force = false;
  const linked = own.filter((track) => track.link).length;
  const count = h("span", { className: "soft" }, `${own.length} 曲中 ${linked} 曲に URL があります`);
  const submit = h("button", { textContent: "曲順に付ける" });
  const links = h("form", { onsubmit: action(linkProblem, async (event) => {
    try {
      const { count: done } = await call("POST", `/api/albums/${id}/links`, { ...read(event.target), force });
      await load();
      event.target.reset();
      count.textContent = `${done} 曲に URL を付けました`;
      force = false;
      submit.textContent = "曲順に付ける";
    } catch (error) {
      if (error.mismatch) { force = true; submit.textContent = "それでも上から順に付ける"; }
      throw error;
    }
  }), oninput: () => { force = false; submit.textContent = "曲順に付ける"; linkProblem.textContent = ""; } },
  h("p", { className: "soft" }, "Spotify アプリでアルバムの曲を1つ押し、Ctrl+A で全曲を選び、Ctrl+C でコピーして、ここに Ctrl+V で貼ります（貼れないときは、ここへドラッグ）。入れなくても、Spotify で再生した曲から自動で付きます。"),
  h("textarea", { name: "text", rows: 3, ariaLabel: "曲の URL", required: true }), linkProblem, h("div", { className: "row" }, submit, count));

  const more = h("form", { onsubmit: action(addProblem, async (event) => {
    await call("POST", `/api/albums/${id}/tracks`, read(event.target));
    await load();
    openAlbum(id);
  }) }, h("textarea", { name: "titles", rows: 2, ariaLabel: "追加する曲名（1行に1曲）", placeholder: "曲名を1行に1曲ずつ。最後の曲の後ろに入ります。", required: true }),
  addProblem, h("div", { className: "row" }, h("button", { textContent: "曲を追加" })));
  show(h("h2", {}, album.title), album.problem && h("p", { className: "soft" }, album.problem),
    h("div", { className: "top" }, coverBox(album), form), h("h3", {}, "曲の URL をまとめて入れる"), links, settings.sides && sideBox(album), h("h3", {}, "足りない曲を加える"), more);
}

// 初めて出たときの曲順と、LP の面やディスク。side は A〜Z（LP の面）、1〜99（ディスク）、+（ボーナス）、空（未設定）
const isDisc = (side) => /^\d+$/.test(side);
const sideName = (side) => side === "+" ? "ボーナス" : !side ? "まだ決めていない曲" : isDisc(side) ? `ディスク ${side}` : `${side}面`;
const nextSide = (side) => isDisc(side) ? (Number(side) < 99 ? String(Number(side) + 1) : "") : side < "Z" ? String.fromCharCode(side.charCodeAt(0) + 1) : "";
const sideRank = (side) => side === "+" ? 1000 : !side ? 1001 : isDisc(side) ? Number(side) : side.charCodeAt(0);
const ownTracks = (id) => tracks.filter((track) => track.album_id === id).sort((a, b) => a.disc - b.disc || a.position - b.position);

function sideGroups(rows) {
  const groups = new Map();
  for (const [id, side] of rows) groups.set(side, [...(groups.get(side) || []), id]);
  return [...groups];
}
const summary = (rows) => sideGroups(rows).map(([side, ids]) => `${sideName(side)} ${ids.length}曲`).join("、");

function sideBox(album, draft, changed = false, message = "") {
  const own = ownTracks(album.id), byId = new Map(own.map((track) => [track.id, track])), problem = note();
  problem.textContent = message;
  const saved = own.some((track) => track.side);
  const inOrder = (rows) => rows.map((row, i) => [row, i]).sort(([a, i], [b, j]) => sideRank(a[1]) - sideRank(b[1]) || i - j).map(([row]) => row);
  const current = () => inOrder([...own].sort((a, b) => (a.spot ?? 9999) - (b.spot ?? 9999)).map((track) => [track.id, track.side]));
  const fromChoice = (choice) => {
    const order = choice.order.filter(([id]) => byId.has(id)), used = new Set(order.map(([id]) => id));
    return [...order, ...own.filter((track) => !used.has(track.id)).map((track) => [track.id, "+"])];
  };
  const choices = album.sides_state === "found" ? album.sides : [];
  const rows = draft || (saved ? current() : choices.length ? fromChoice(choices[0]) : null);
  const box = h("section", { id: "sides" });
  if (changed) box.dataset.changed = "1";
  const redraw = (next, edited = true) => { const top = dialog.scrollTop; box.replaceWith(sideBox(albums.get(album.id), next, edited)); dialog.scrollTop = top; };
  const save = (value) => action(problem, async () => {
    await call("PUT", `/api/albums/${album.id}/sides`, { tracks: value });
    delete box.dataset.changed;
    await load();
    redraw(undefined, false);
  });

  const parts = [h("h3", {}, "初めて出たときの面と曲順")];
  if (album.sides_state === "wait") parts.push(h("p", { className: "soft", role: "status" }, "MusicBrainz で候補を探しています。混んでいると時間がかかります。閉じてもかまいません。"));
  else if (choices.length) parts.push(h("p", { className: "soft" }, saved ? "候補から選び直せます。" : "候補が見つかりました。確かめてから「この内容で入れる」を押してください。"),
    choices.map((choice) => {
      const value = fromChoice(choice), on = rows && JSON.stringify(rows) === JSON.stringify(value);
      return h("button", { type: "button", className: "choice", ariaPressed: String(on), onclick: () => redraw(value) },
        h("span", {}, h("strong", {}, `${choice.year}年の ${choice.form}${choice.first ? "" : "（再発）"}`), h("br"), summary(value),
          choice.missing.length > 0 && h("small", {}, h("br"), `このアルバムにない曲：${choice.missing.join("、")}`)));
    }));
  else if (!saved) parts.push(h("p", { className: "soft" }, album.sides_state === "none" ? "候補は見つかりませんでした。手で区切れます。" : "候補を探すか、手で区切ります。"));

  const canFind = album.group_mbid && album.state === "done" && album.sides_state !== "wait";
  const find = canFind && h("button", { type: "button", textContent: album.sides_state === "" ? "候補を探す" : "候補を探し直す", onclick: action(problem, async () => {
    await call("POST", `/api/albums/${album.id}/sides/find`, {});
    delete box.dataset.changed;
    await load();
    redraw(undefined, false);
  }) });

  if (!rows) {
    const start = (disc) => redraw(own.map((track) => [track.id, disc ? String(Math.min(99, track.disc)) : "A"]));
    parts.push(problem, h("div", { className: "row" }, find, own.length > 0 && [
      h("button", { type: "button", textContent: "LP として手で区切る", onclick: () => start(false) }),
      h("button", { type: "button", textContent: "CD・配信として手で区切る", onclick: () => start(true) })]));
    box.append(...parts.flat(Infinity).filter(Boolean));
    return box;
  }

  const sides = [...new Set(rows.map(([, side]) => side))];
  const shiftRow = (i, step) => {
    const next = rows.map((row) => [...row]), near = next[i + step];
    // 面の境目では、曲順はそのままで、隣の面へ移す
    if (!near) return;
    if (near[1] !== next[i][1]) next[i][1] = near[1]; else [next[i], next[i + step]] = [near, next[i]];
    redraw(next);
  };
  const split = (i, side) => redraw(inOrder(rows.map(([id, old], n) => [id, n >= i && old === rows[i][1] ? side : old])));
  const small = (text, label, work, disabled = false) => h("button", { type: "button", textContent: text, ariaLabel: label, title: label, disabled, onclick: work });
  const list = h("div", { className: "sides" });
  rows.forEach(([id, side], i) => {
    const track = byId.get(id), first = i === 0 || rows[i - 1][1] !== side;
    if (first) {
      const seconds = rows.filter((row) => row[1] === side).reduce((sum, row) => sum + (byId.get(row[0]).length || 0), 0);
      list.append(h("h4", {}, sideName(side), " ", h("span", { className: "soft" }, clock(seconds))));
    }
    const normal = side && side !== "+", next = normal && nextSide(side);
    list.append(h("div", { className: "song" }, h("span", { className: "name", title: track.title }, track.title), h("span", { className: "soft" }, clock(track.length)),
      next && !first && small(`ここから${sideName(next)}`, `${track.title} から ${sideName(next)} にする`, () => split(i, next)),
      normal && small("ここからボーナス", `${track.title} からボーナスにする`, () => split(i, "+")),
      small("▲", `${track.title} を上へ`, () => shiftRow(i, -1), i === 0), small("▼", `${track.title} を下へ`, () => shiftRow(i, 1), i === rows.length - 1)));
  });
  const main = sides.filter((side) => side && side !== "+"), disc = main.some(isDisc);
  const convert = () => redraw(rows.map(([id, side]) => {
    const n = main.indexOf(side);
    return [id, n < 0 ? side : disc ? String.fromCharCode(65 + Math.min(n, 25)) : String(n + 1)];
  }));
  parts.push(list, problem, h("div", { className: "row" },
    h("button", { type: "button", className: "primary", textContent: "この内容で入れる", disabled: saved && !changed, onclick: save(rows) }),
    changed && h("button", { type: "button", textContent: "変更をやめる", onclick: () => redraw(undefined, false) }),
    main.length > 0 && h("button", { type: "button", textContent: disc ? "LP の面に変える" : "CD・配信のディスクに変える", onclick: convert }), find,
    saved && remover("面の情報を消す", problem, () => save(own.map((track) => [track.id, ""]))({ preventDefault() {}, currentTarget: {} }))));
  box.append(...parts.flat(Infinity).filter(Boolean));
  return box;
}

function refreshSides() {
  const box = $("sides");
  if (box && opened && !box.dataset.changed && albums.has(opened)) box.replaceWith(sideBox(albums.get(opened)));
}

// シャッフル。混ぜるのはアプリ側で、ここでは条件を選び、結果を見せて保存する
const UNITS = { track: "曲", side: "片面", album: "アルバム" };
let mix = { unit: "track", time: "120", minutes: "", bonus: false, lp: false };
try { mix = { ...mix, ...JSON.parse(localStorage.getItem("mix")) }; } catch { /* 初回 */ }

function openMixer() {
  opened = null;
  const problem = note(), result = h("div", { id: "mixed" });
  const option = (value, text) => h("option", { value }, text);
  const pickBox = (name, label, value, options) => { const box = h("select", { name }, options); box.value = value; if (box.selectedIndex < 0) box.selectedIndex = 0; return h("label", {}, label, box); };
  const now = [...shown], special = narrowed();
  const sources = [option("all", `すべての曲（${tracks.length}）`), special && option("shown", `今の絞り込み（${now.length}）`),
    ...playlists.map((list) => option(String(list.id), `${list.name}（${list.tracks.length}）`))].filter(Boolean);
  const units = Object.entries(UNITS).filter(([unit]) => unit !== "side" || settings.sides).map(([unit, text]) => option(unit, text));
  const times = [["60", "1時間"], ["90", "1時間半"], ["120", "2時間"], ["180", "3時間"], ["240", "4時間"], ["300", "5時間"], ["", "決めない（全部）"], ["other", "分で決める"]];
  const minutes = field("minutes", "分", mix.minutes, { inputMode: "numeric", placeholder: "75" });
  const bonus = h("input", { type: "checkbox", name: "bonus", checked: mix.bonus });
  const lp = h("input", { type: "checkbox", name: "lp", checked: mix.lp });
  const bonusLine = h("label", { className: "check" }, bonus, h("span", {}, "ボーナストラックも入れる"));
  const lpLine = h("label", { className: "check" }, lp, h("span", {}, "LP の面だけを使う（CD や、面の情報がないアルバムは入れない）"));
  const hint = h("p", { className: "soft" });
  const songsOf = (source) => source === "all" ? tracks : source === "shown" ? now : inList(playlists.find((list) => String(list.id) === source));
  // 年代とジャンルの候補と曲数は、「どこから」に合わせて変える
  const narrow = () => {
    const some = songsOf(form.elements.source.value);
    for (const [name, options, none] of [["decade", decades(some), "すべて（年が入っていません）"], ["genre", genres(some), "すべて（ジャンルが入っていません）"]]) {
      const box = form.elements[name], before = box.value;
      box.replaceChildren(option("", options.length ? "すべて" : none), ...options.map(([value, text]) => option(value, text)));
      box.value = options.some(([value]) => value === before) ? before : "";
      box.disabled = !options.length;
    }
  };
  const button = h("button", { className: "primary", textContent: "混ぜる" });
  const settle = () => {
    minutes.hidden = form.elements.time.value !== "other";
    const unit = form.elements.unit.value;
    lpLine.hidden = !settings.sides || unit !== "side";
    bonusLine.hidden = !settings.sides || (unit === "side" && lp.checked);
    hint.textContent = unit === "track" ? "1曲ずつ混ぜます。" : unit === "side"
      ? "面の中の曲順はそのままで、面の順番を混ぜます。" + (lp.checked ? "" : "CD はディスクごと、面の情報がないアルバムは1枚まるごとです。") + "選んだ範囲の曲を含む面を、まるごと使います。"
      : "アルバムの中の曲順はそのままで、アルバムの順番を混ぜます。選んだ範囲の曲を含むアルバムを、まるごと使います。";
    if (form.elements.time.value && unit !== "track") hint.textContent += "途中では切らないので、時間は前後します。";
  };
  const form = h("form", { onchange: (event) => { if (event.target.name === "source") narrow(); settle(); result.replaceChildren(); button.textContent = "混ぜる"; }, onsubmit: action(problem, async () => {
    const { source, unit, time, minutes: typed, decade, genre } = read(form);
    if (time === "other" && !typed.trim()) throw new Error("何分にするかを入れてください。");
    mix = { unit, time, minutes: typed, bonus: bonus.checked, lp: lp.checked };
    localStorage.setItem("mix", JSON.stringify(mix));
    const ids = songsOf(source).filter((track) => (!decade || TESTS.decade(track, decade)) && (!genre || TESTS.genre(track, genre))).map((track) => track.id);
    if (!ids.length) throw new Error("この年代とジャンルの両方に合う曲がありません。");
    const { chunks } = await call("POST", "/api/shuffle", { tracks: ids, unit, minutes: time === "other" ? typed : time, bonus: bonus.checked, lp: lp.checked });
    button.textContent = "もう一度混ぜる";
    result.replaceChildren(...mixed(chunks, unit, problem));
  }) }, h("h2", {}, "シャッフル"), h("div", { className: "fields" },
    pickBox("source", "どこから", special ? "shown" : view ? String(view) : "all", sources), pickBox("unit", "何を単位に", mix.unit, units),
    pickBox("decade", "年代", "", [option("", "すべて")]), pickBox("genre", "ジャンル", "", [option("", "すべて")]),
    pickBox("time", "時間", mix.time, times.map(([value, text]) => option(value, text))), minutes),
  hint, lpLine, bonusLine,
  problem, h("div", { className: "row" }, button, closer()));
  narrow();
  settle();
  show(form, result);
}

function mixed(chunks, unit, problem) {
  const byId = new Map(tracks.map((track) => [track.id, track])), ids = chunks.flatMap((chunk) => chunk.tracks);
  const total = chunks.reduce((sum, chunk) => sum + chunk.seconds, 0), day = new Date();
  const name = field("name", "名前", `${UNITS[unit]}シャッフル ${day.getMonth() + 1}月${day.getDate()}日`, { wide: true, required: true, maxLength: 200 });
  const count = unit === "track" ? "" : `${chunks.length} ${unit === "side" ? "面" : "枚"}・`;
  return [h("h3", {}, `${count}${ids.length} 曲・${clock(total)}`),
    h("form", { onsubmit: action(problem, async (event) => {
      const { id } = await call("POST", "/api/playlists", { name: read(event.target).name, tracks: ids });
      dialog.close();
      go(id);
      await load();
      say("保存しました。「URL をコピー」で Spotify のプレイリストに貼れます。聴くときは、Spotify のシャッフルをオフにしてください。");
    }) }, h("div", { className: "fields" }, name), h("div", { className: "row" }, h("button", { textContent: "プレイリストに保存" }))),
    h("ol", { className: "mixed" }, chunks.map((chunk) => {
      const first = byId.get(chunk.tracks[0]), album = albums.get(chunk.album);
      return h("li", {}, h("span", { className: "name" }, unit === "track" ? first?.title : [album?.title, chunk.side && sideName(chunk.side)].filter(Boolean).join(" — "), " ",
        h("span", { className: "soft" }, unit === "track" ? first?.shownArtist : `${album?.artist}・${chunk.tracks.length} 曲`)), h("span", { className: "soft" }, clock(chunk.seconds)));
    }))];
}

// 設定
function openSettings() {
  opened = null;
  const problem = note(), all = h("div", { id: "all-sides" });
  const check = h("input", { type: "checkbox", checked: Boolean(settings.sides), onchange: async () => {
    problem.textContent = "";
    check.disabled = true;
    try { await call("PATCH", "/api/settings", { sides: check.checked }); await load(); await checkHeard(); }
    catch (error) { problem.textContent = error.message; check.checked = Boolean(settings.sides); }
    check.disabled = false;
    drawAllSides();
  } });
  show(h("h2", {}, "設定"), h("label", { className: "check" }, check, h("span", {}, "LP の面とボーナストラックの情報を使う")),
    h("p", { className: "soft" }, "アルバムの編集画面で、A面・B面やボーナストラックの区切りと、初めて出たときの曲順を持てます。新しく入れるアルバムは、候補を自動で探します。オフにしても、入れた情報は消えません。"),
    problem, all, h("div", { className: "row" }, closer()));
  drawAllSides();
  checkHeard();
}

function drawAllSides() {
  const box = $("all-sides");
  if (!box) return;
  if (!settings.sides || !sideCounts) return box.replaceChildren();
  const problem = note(), n = sideCounts;
  const work = (name) => action(problem, async () => { sideCounts = await call("POST", `/api/sides/${name}`, {}); await load(); drawAllSides(); });
  // 確かめ待ちのアルバムを、上から順に開く
  const review = [...albums.values()].filter((album) => album.sides_state === "found" && !ownTracks(album.id).some((track) => track.side));
  box.replaceChildren(...[h("h3", {}, "登録済みのアルバム"),
    h("p", { role: "status" }, `入力済み ${n.done} 枚・候補あり ${review.length} 枚・見つからない ${n.none} 枚・まだ調べていない ${n.new} 枚`),
    n.wait > 0 && h("p", { className: "soft" }, `調べています。残り ${n.wait} 枚。閉じても裏で続き、アプリを終了しても次の起動で続きから調べます。`),
    problem,
    h("div", { className: "row" }, ...[
      n.wait > 0 ? h("button", { type: "button", textContent: "調べるのを止める", onclick: work("stop") })
        : n.new > 0 && h("button", { type: "button", textContent: `まだの ${n.new} 枚を調べる`, onclick: work("find") }),
      n.sure > 0 && h("button", { type: "button", className: "primary", textContent: `よく合う ${n.sure} 枚をまとめて入れる`, onclick: work("accept") })].filter(Boolean)),
    n.sure > 0 && h("p", { className: "soft" }, "「よく合う」は、候補が1つだけで、初めの年の盤と全曲が合ったアルバムです。"),
    review.length > 0 && h("details", { open: Boolean(box.querySelector("details")?.open) }, h("summary", {}, `候補があるアルバム ${review.length} 枚`),
      review.map((album) => h("button", { type: "button", className: "choice", onclick: () => { openAlbum(album.id); $("sides")?.scrollIntoView(); } },
        h("span", {}, album.title, " ", h("span", { className: "soft" }, album.artist)))))].filter(Boolean));
}

const settingsButton = h("button", { type: "button", id: "settings", hidden: true, textContent: "設定", onclick: openSettings });
$("quit")?.before(h("span", { className: "gap" }), settingsButton);

// 操作
dialog.addEventListener("close", () => { opened = null; });
document.addEventListener("paste", (event) => {
  const file = [...event.clipboardData.files].find((one) => one.type.startsWith("image/"));
  if (file && dialog.open && opened) { event.preventDefault(); putCover(file); }
});
// 枠の外に画像を落としても、画面が画像に切り替わらないようにする。文字や URL は、入力欄にそのまま落とせる
for (const name of ["dragover", "drop"]) document.addEventListener(name, (event) => {
  if (event.dataTransfer.types.includes("Files") || !event.target.closest?.("input, textarea")) event.preventDefault();
});
$("search").addEventListener("input", draw);
$("view")?.addEventListener("change", (event) => { go(Number(event.target.value)); draw(); });

$("add").addEventListener("submit", async (event) => {
  event.preventDefault();
  say();
  try {
    await call("POST", "/api/albums", { link: $("add-link").value });
    $("add-link").value = "";
    await load();
  } catch (error) { say(error.message); }
});

$("by-name").addEventListener("click", () => {
  const problem = note();
  opened = null;
  show(h("form", { onsubmit: action(problem, async (event) => {
    await call("POST", "/api/albums", read(event.target));
    dialog.close();
    await load();
  }) }, h("h2", {}, "名前で追加"), h("div", { className: "fields" }, field("title", "アルバム名", "", { required: true }), field("artist", "アーティスト", "")),
  problem, h("div", { className: "row" }, h("button", { className: "primary", textContent: "探して追加" }), closer())));
});

// Spotify で再生した曲に URL が付いたら、表を読み直す
let heard = null;
async function checkHeard() {
  if (document.hidden) return;
  try {
    const { count, title, sides } = await call("GET", "/api/heard");
    if (sides) {
      const before = sideCounts;
      sideCounts = sides;
      // 調べている間は、見ている画面に関わるときだけ読み直す
      if (before && JSON.stringify(before) !== JSON.stringify(sides) && (dialog.open || !sides.wait)) {
        await load();
        refreshSides();
      }
      if (JSON.stringify(before) !== JSON.stringify(sides)) drawAllSides();
    }
    if (heard !== null && count > heard) {
      await load();
      $("total").append(`　♪ 「${title}」に URL を付けました`);
    }
    heard = count;
  } catch { /* 終了中など。操作したときに知らせる */ }
}
const listening = setInterval(checkHeard, 3000);

$("quit")?.addEventListener("click", async () => {
  try {
    await call("POST", "/api/quit", {});
    clearTimeout(timer);
    clearInterval(listening);
    document.body.replaceChildren(h("p", { className: "ended" }, "music-notes を終了しました。このタブは閉じてかまいません。"));
  } catch (error) { say(error.message); }
});

refresh();
