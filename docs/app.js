"use strict";
const REPO = "Alexeyhehey/dota-tracker";
const CDN = "https://cdn.cloudflare.steamstatic.com";
const LEGACY_HERO_ORDER = ["67", "8", "104", "44"];
const SEV = { bad: "Плохо", warn: "Внимание", good: "Хорошо", info: "Справка" };
// bench.json: lh = [p50, p75, p90], gpm = [p50, p75] турнирных матчей OpenDota
const P50 = "медиана профи", P75 = "лучшая четверть профи";
const MEDALS = ["Herald", "Guardian", "Crusader", "Archon", "Legend", "Ancient", "Divine", "Immortal"];
function medal(rt) {
  const t = Math.floor(rt / 10), s = rt % 10;
  if (!MEDALS[t - 1]) return String(rt);
  return t < 8 && s ? MEDALS[t - 1] + " " + ["I", "II", "III", "IV", "V"][s - 1] : MEDALS[t - 1];
}
const S = { idx: null, player: null, p: null, c: null, bench: null, ai: null, votes: null, draft: null, aiIn: null,
  server: false, me: null, sv: null };

/* ---------- строки интерфейса ---------- */
// Строки кабинета идут через t(ключ, русский текст): следующий этап положит английские в STRINGS по ключу.
const STRINGS = {};
const t = (key, ru) => STRINGS[key] ?? ru;

/* ---------- утилиты ---------- */
function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}
function add(parent, ...kids) {
  for (const k of kids) if (k != null && k !== false) parent.append(k);
  return parent;
}
function fmt(n, d) {
  if (!Number.isFinite(n)) return "—";
  if (d == null) d = Number.isInteger(n) ? 0 : 1;
  return n.toFixed(d).replace(".", ",");
}
const outcomeText = (win) => win == null ? "Исход неизвестен" : win ? "Победа" : "Поражение";
const pct = (w, g, d = 0) => (g ? fmt((w / g) * 100, d) + " %" : "—");
const dur = (s) => s == null ? "—" : Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
const dt = (t, long) => t == null ? "—" :
  new Date(t * 1000).toLocaleString("ru-RU", long
    ? { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }
    : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const dshort = (t) => new Date(t * 1000).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" });
function link(href, text, cls, ext) {
  const a = h("a", cls, text);
  a.href = href;
  if (ext) { a.target = "_blank"; a.rel = "noopener noreferrer"; }
  return a;
}
function img(kind, key, cls) {
  const rec = S.c[kind][key];
  const i = h("img", cls);
  i.alt = rec ? rec[0] : String(key);
  i.title = i.alt;
  i.loading = "lazy";
  i.decoding = "async";
  i.addEventListener("error", () => {
    const p = h("span", (cls || "") + " noimg", i.alt.slice(0, 2));
    p.title = i.alt;
    i.replaceWith(p);
  });
  if (typeof rec?.[1] === "string" && rec[1].startsWith("/apps/")) i.src = CDN + rec[1];
  else i.hidden = true;
  return i;
}
const heroName = (id) => (S.c.heroes[id] ? S.c.heroes[id][0] : "Герой " + id);
const itemName = (k) => (S.c.items[k] ? S.c.items[k][0] : k);
function heroCell(id) {
  const s = h("span", "cell");
  add(s, img("heroes", id, "himg"), h("span", null, heroName(id)));
  return s;
}
const kfmt = (x) => (x >= 1000 ? (x / 1000).toFixed(1) + "k" : String(x));
const fact = (v, t) => add(h("div"), h("b", "num", v), h("span", null, t));
// Золото за матч: от убийств героев и от фарма (крипы + лес), в GPM; только у разобранных реплеев.
function goldFact(m) {
  const g = m.gsrc;
  if (!g || !m.dur) return null;
  const min = m.dur / 60;
  return fact(`${Math.round(g.kill / min)} / ${Math.round(g.farm / min)}`, "GPM: убийства / фарм");
}
function iconFig(key, label) {
  const f = h("figure");
  add(f, img("items", key, "iimg"));
  if (!S.c.items[key]) f.append(h("span", null, key));
  if (label != null) f.append(h("span", null, label));
  return f;
}
async function getJson(path, optional) {
  const r = await fetch("data/" + path, { cache: "no-cache" });
  if (!r.ok) {
    if (optional) return null;
    throw new Error(path + ": " + r.status);
  }
  return r.json();
}
const record = (value) => value && typeof value === "object" && !Array.isArray(value);
const poolOrder = (pool, order) => [...new Set([...(order || LEGACY_HERO_ORDER), ...Object.keys(pool)])]
  .filter((id) => Object.hasOwn(pool, id));
const trackedHeroes = () => poolOrder(S.p.heroes, S.c.hero_order);
const draftPool = () => poolOrder(S.draft.core || {}, S.draft.hero_order || S.c.hero_order);
const state = (text, err) => h("div", "state" + (err ? " err" : ""), text);

/* ---------- просто или подробно ---------- */
// По умолчанию страницы короткие: итог и цель. «Подробно» добавляет числа, графики, таблицы и разбор ИИ.
let detailChoice = null;  // выбор в этой вкладке; между посещениями хранится в localStorage
const detailed = () => detailChoice ?? lsGet(LKEY.detail) === "1";
function detailButton(text, cls) {
  const on = detailed();
  const b = h("button", cls, text);
  b.type = "button";
  b.setAttribute("aria-pressed", String(on));
  b.addEventListener("click", () => {
    detailChoice = !on;
    lsSet(LKEY.detail, on ? null : "1");
    footer();
    render(false, true);
  });
  return b;
}
const detailInvite = (what) => add(h("p", "more"), detailButton("Показать подробно", "more-btn"), h("span", "muted", what));
// Доля пути до цели для полоски: 100 — цель достигнута, в какую бы сторону она ни была.
function closeness(now, target) {
  if (!Number.isFinite(now) || !Number.isFinite(target)) return 0;
  const lo = Math.min(now, target), hi = Math.max(now, target);
  return hi > 0 ? Math.round(Math.max(0, lo) / hi * 100) : 100;
}
function track(now, target, cls) {
  const bar = h("div", "bar " + cls), fill = h("i");
  fill.style.width = closeness(now, target) + "%";
  bar.append(fill);
  bar.setAttribute("aria-hidden", "true");
  return bar;
}

/* ---------- режим сервера: вход, аккаунт, голоса ---------- */
const AVATAR = "https://avatars.steamstatic.com/";
const DL = "https://github.com/" + REPO + "/releases/download/stable/";
const own = () => !!S.me && S.me.account_id === S.player.account_id;
const post = (path, body, method = "POST") => fetch(path, { method, headers: { "Content-Type": "application/json" },
  body: body == null ? undefined : JSON.stringify(body) });
const put = (path, body) => post(path, body, "PUT");
function avatar(url, size) {
  if (typeof url !== "string" || !url.startsWith(AVATAR)) return null;
  const i = h("img", "avatar");
  i.src = url; i.alt = ""; i.width = i.height = size;
  return i;
}
// Под сервером /api/me отвечает JSON с ключом user; любой другой исход — статический сайт без новых элементов.
async function loadMe() {
  try {
    const r = await fetch("/api/me");
    const j = r.ok ? await r.json() : null;
    if (!record(j) || !("user" in j)) return;
    S.server = true;
    S.me = j.user || null;
  } catch { return; }
  if (!S.me) return;
  try {
    const r = await fetch("/api/votes");
    S.sv = r.ok ? await r.json() : null;
  } catch { S.sv = null; }
  if (!record(S.sv?.votes)) S.sv = { votes: {}, totals: {} };
  if (!record(S.sv.totals)) S.sv.totals = {};
}
const voteText = (v) => v === "=" ? "равны" : "вариант " + v;
// Голосование за свои два разбора: после успеха выбор выделен и его можно поменять.
function voteBlock(id, mine) {
  const box = h("div", "votes");
  box.style.marginTop = "12px";
  if (!own()) return add(box, link("/auth/steam", "Войдите через Steam, чтобы проголосовать"));
  const label = h("span", "muted"), msg = h("span", "muted"), btns = [];
  const paint = () => {
    const v = S.sv.votes[id]?.value;
    label.textContent = v ? "Ваш голос: " + voteText(v) : "Какой разбор лучше?";
    btns.forEach(([k, b]) => b.setAttribute("aria-pressed", String(k === v)));
  };
  add(box, label);
  [["A", "Вариант A"], ["B", "Вариант B"], ["=", "Равны"]].forEach(([k, t]) => {
    const b = h("button", "vote", t);
    b.addEventListener("click", async () => {
      msg.textContent = "";
      const exp = S.aiIn?.exp;
      try {
        const r = await post("/api/vote", { match_id: Number(id), value: k, exp,
          models: [mine.A.model, mine.B.model].join(", ").slice(0, 120) });
        if (!r.ok) throw new Error(r.status);
        const old = S.sv.votes[id], tot = (S.sv.totals[exp] ??= { A: 0, B: 0, "=": 0 });
        if (old?.exp === exp && tot[old.value]) tot[old.value]--;
        tot[k] = (tot[k] || 0) + 1;
        S.sv.votes[id] = { value: k, exp };
        paint();
      } catch { msg.textContent = "Не удалось отправить голос, попробуйте ещё раз."; }
    });
    btns.push([k, b]);
    box.append(b);
  });
  box.append(msg);
  paint();
  return box;
}

/* ---------- обезличенная статистика ---------- */
// Только вид события и поля из белого списка сервера; браузер с «Не отслеживать» ничего не шлёт.
const VISIT_EVERY = 30 * 60 * 1000;
const VISIT_SECTIONS = ["home", "match", "hero", "draft", "account"];
const goalsSent = new Set();
const noTrack = () => globalThis.navigator?.doNotTrack === "1";
function usage(kind, props) {
  if (!S.server || noTrack()) return;
  post("/api/usage", { kind, ...props }).catch(() => {});
}
function visit(route) {
  if (!VISIT_SECTIONS.includes(route)) return;
  const key = "dt_visit:" + route, now = Date.now(), last = Number(lsGet(key));
  if (!S.server || noTrack() || (Number.isFinite(last) && now - last < VISIT_EVERY && now >= last)) return;
  lsSet(key, String(now));
  usage("visit", { section: route, mode: detailed() ? "detailed" : "simple" });
}
function goalShown(matchId, rule) {
  const key = matchId + ":" + rule;
  if (goalsSent.has(key) || !Number.isSafeInteger(Number(matchId))) return;
  goalsSent.add(key);
  usage("goal_shown", { match_id: Number(matchId), rule_id: rule });
}

/* ---------- линейный график (SVG) ---------- */
const NS = "http://www.w3.org/2000/svg";
function sv(tag, attrs, text) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text != null) e.textContent = text;
  return e;
}
function niceStep(raw) {
  const p = Math.pow(10, Math.floor(Math.log10(raw)));
  const f = raw / p;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p;
}
/* Один график — одна мысль: линия игрока с лёгкой заливкой и один ориентир.
   points:[{x,y,title}] (y=null пропускается); ma — линия идёт по среднему из 5 игр, отдельная игра видна при наведении;
   series:{name, points:[{x,y}]} — вторая линия на тех же осях; lines:[{y}] — горизонтальный ориентир (подпись — в ключах);
   labels:[x] — у каких точек подписать значение (последняя подписана всегда); xTicks:[{x,label}]. */
function lineChart(o) {
  const W = 560, H = 230, L = 40, R = 46, T = 22, B = 28;
  const pts = (o.points || []).filter((p) => p.y != null).sort((a, b) => a.x - b.x);
  const lines = o.lines || [], ticks = o.xTicks || [], second = o.series?.points || [];
  const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": o.label || "График" });
  const wrap = add(h("div", "chart-wrap"), svg);
  if (!pts.length) {
    svg.append(sv("text", { x: W / 2, y: H / 2, class: "empty" }, "Нет данных для графика"));
    return wrap;
  }
  const avg = o.ma !== false && pts.length > 2;
  const ys = [...pts.map((p) => p.y), ...lines.map((l) => l.y), ...second.map((p) => p.y)];
  let lo = Math.min(...ys), hi = Math.max(...ys);
  if (o.yMin != null) lo = Math.min(lo, o.yMin);
  if (hi === lo) { hi += 1; lo -= 1; }
  const step = niceStep((hi - lo) / 3);
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil((hi + (hi - lo) * 0.04) / step) * step;
  const xv = [...pts.map((p) => p.x), ...second.map((p) => p.x), ...ticks.map((t) => t.x)];
  let x0 = Math.min(...xv), x1 = Math.max(...xv);
  if (x0 === x1) { x0 -= 1; x1 += 1; }
  const sx = (x) => L + ((x - x0) / (x1 - x0)) * (W - L - R);
  const sy = (y) => T + (1 - (y - lo) / (hi - lo)) * (H - T - B);
  const shown = pts.map((p, i) => {
    const w = pts.slice(Math.max(0, i - 4), i + 1);
    const v = avg ? w.reduce((sum, q) => sum + q.y, 0) / w.length : p.y;
    return { ...p, v, px: sx(p.x), py: sy(v) };
  });
  for (let v = lo; v <= hi + 1e-9; v += step) {
    svg.append(sv("line", { x1: L, x2: W - R, y1: sy(v), y2: sy(v), class: "grid-l" }));
    svg.append(sv("text", { x: L - 8, y: sy(v) + 4, "text-anchor": "end" }, fmt(v, step < 1 ? 1 : 0)));
  }
  ticks.forEach((t, i) => svg.append(sv("text", {
    x: sx(t.x), y: H - 8, "text-anchor": i === 0 ? "start" : i === ticks.length - 1 ? "end" : "middle",
  }, t.label)));
  if (shown.length > 1) {
    const path = shown.map((p) => p.px + "," + p.py).join(" ");
    svg.append(sv("polygon", { class: "area", points: `${shown[0].px},${sy(lo)} ${path} ${shown.at(-1).px},${sy(lo)}` }));
  }
  // ориентир — тонкая линия; что это и сколько, написано в ключах над графиком
  const texts = [];
  lines.forEach((l) => svg.append(sv("line", { x1: L, x2: W - R, y1: sy(l.y), y2: sy(l.y), class: "ref" })));
  if (second.length > 1) svg.append(sv("polyline", { class: "series", points: second.map((p) => sx(p.x) + "," + sy(p.y)).join(" ") }));
  second.forEach((p) => svg.append(sv("circle", { cx: sx(p.x), cy: sy(p.y), r: 4, class: "series-dot" })));
  if (shown.length > 1) svg.append(sv("polyline", { class: "main", points: shown.map((p) => p.px + "," + p.py).join(" ") }));
  const last = shown.at(-1), round = (v) => fmt(v, Number.isInteger(v) || Math.abs(v) >= 100 ? 0 : 1);
  (o.labels || []).forEach((x) => {
    const p = shown.find((q) => q.x === x);
    if (p && p !== last) texts.push(sv("text", { x: p.px, y: p.py - 10, "text-anchor": "middle", class: "val" }, round(p.v)));
  });
  svg.append(sv("circle", { cx: last.px, cy: last.py, r: 4.5, class: "end" }));
  texts.push(sv("text", { x: last.px + 9, y: last.py + 4, class: "val" }, round(last.v)));
  texts.forEach((t) => svg.append(t));
  // наведение: ближайшая точка, вертикаль и подсказка с её значениями
  const cross = sv("line", { y1: T, y2: H - B, class: "cross", visibility: "hidden" });
  const hot = sv("circle", { r: 5, class: "hot", visibility: "hidden" });
  const tip = h("div", "chart-tip");
  tip.hidden = true;
  svg.append(cross, hot);
  wrap.append(tip);
  svg.addEventListener("pointermove", (event) => {
    const box = svg.getBoundingClientRect();
    const x = (event.clientX - box.left) / box.width * W;
    const p = shown.reduce((best, q) => Math.abs(q.px - x) < Math.abs(best.px - x) ? q : best);
    const other = second.find((q) => q.x === p.x);
    for (const [k, v] of [["x1", p.px], ["x2", p.px], ["visibility", "visible"]]) cross.setAttribute(k, v);
    for (const [k, v] of [["cx", p.px], ["cy", sy(p.y)], ["visibility", "visible"]]) hot.setAttribute(k, v);
    tip.textContent = (p.title || fmt(p.y)) + (avg ? ` · среднее по 5 играм: ${round(p.v)}` : "")
      + (other ? ` · ${o.series.name}: ${fmt(other.y)}` : "");
    tip.className = "chart-tip" + (p.px < W * 0.3 ? " at-left" : p.px > W * 0.7 ? " at-right" : "");
    tip.style.left = p.px / W * 100 + "%";
    tip.style.top = sy(p.y) / H * 100 + "%";
    tip.hidden = false;
  });
  svg.addEventListener("pointerleave", () => {
    cross.setAttribute("visibility", "hidden");
    hot.setAttribute("visibility", "hidden");
    tip.hidden = true;
  });
  return wrap;
}
function chartBox(title, chart, keys) {
  const b = h("section", "panel chart-box");
  const hd = h("h3", null, title);
  if (keys) hd.append(keys);
  return add(b, hd, chart);
}
// Ключи серий: [класс значка, подпись]; строка без значка — пояснение.
function legend(keys) {
  const l = h("span", "legend");
  keys.forEach((k) => l.append(typeof k === "string" ? h("span", null, k) : add(h("span"), h("i", k[0]), k[1])));
  return l;
}

/* ---------- Обзор ---------- */
function viewHome() {
  const o = S.p.overview, m = o.mmr, root = h("div");
  const pr = S.p.profile;
  if (pr?.name) root.append(add(h("h1", "who-name"), avatar(pr.avatar, 32), h("span", null, pr.name)));
  else root.append(h("h1", null, "Обзор"));
  const latest = S.p.matches[0];
  const full = detailed();
  if (latest?.id != null) {
    const summary = add(h("div", "overview-latest-meta"), heroCell(latest.hero),
      h("span", latest.win == null ? "muted" : latest.win ? "win" : "loss", outcomeText(latest.win)),
      Number.isFinite(latest.t) ? h("span", "muted num", dt(latest.t, true)) : null);
    root.append(add(h("section", "panel overview-latest"),
      add(h("div", "overview-latest-head"), add(h("div"), h("h2", null, "Последний матч"), summary),
        link("#/match/" + latest.id, "Открыть разбор", "btn")),
      goalCard(reviewOf(latest).goal, "в этой игре", latest.id)));
  }
  const card = h("section", "panel");
  const top = h("div", "mmr");
  const est = h("div");
  add(est, h("div", "muted", "Оценка MMR"), h("div", "big num", fmt(m.est, 0)));
  add(top, est, add(h("div"), h("div", "muted", "Медаль"), h("div", null, m.medal || "—"),
    m.medal_floor != null ? h("div", "muted num", m.medal_ceil != null
      ? "диапазон " + fmt(m.medal_floor, 0) + "–" + fmt(m.medal_ceil, 0) : "от " + fmt(m.medal_floor, 0)) : null));
  if (full && m.lobby_mmr) add(top, add(h("div"), h("div", "muted", "Средний MMR лобби"), h("div", "num", fmt(m.lobby_mmr, 0)),
    h("div", "muted num", m.lobby_n == null
      ? "по рейтинговым матчам" : `по ${m.lobby_n} из последних 10 рейтинговых`)));
  card.append(top);
  const bar = h("div", "bar");
  const fill = h("i");
  fill.style.width = Math.max(0, Math.min(100, ((m.est - m.anchor) / (m.target - m.anchor)) * 100)) + "%";
  bar.append(fill);
  bar.setAttribute("role", "img");
  bar.setAttribute("aria-label", `Прогресс от ${m.anchor} к ${m.target}`);
  card.append(bar, add(h("div", "bar-labels num"), h("span", null, "старт " + fmt(m.anchor, 0)), h("span", null, "цель " + fmt(m.target, 0))));
  const f = h("div", "facts");
  if (full) add(f, fact(`${m.w} / ${m.l}`, "победы / поражения в рейтинге с якоря"),
    fact(m.wr30 == null ? "—" : fmt(m.wr30 * 100, 1) + " %", "винрейт последних 30 рейтинговых"),
    fact(m.per_game ? "±" + m.per_game : "—", "MMR за игру"),
    fact([o.wins, o.decided ?? o.games].join(" / "), "победы / матчи с известным исходом"));
  if (full) card.append(f);
  if (full && m.note) card.append(h("p", "note", m.note + " (по счёту игр было бы " + fmt(m.est_raw, 0) + ")."));
  if (full && m.unranked) card.append(h("p", "note", "Неранговых игр после якоря: " + m.unranked + ". Они MMR не меняют."));
  card.append(h("p", "note", m.games_needed === 0 ? "Цель достигнута."
    : m.games_needed != null ? "До цели при текущем винрейте: примерно " + fmt(m.games_needed, 0) + " игр."
    : m.wr30 == null ? "Пока недостаточно данных для прогноза."
    : "При таком винрейте прогнозируемого прироста нет."));
  root.append(card);
  const sec = h("div", "grid");
  sec.style.marginTop = "16px";
  (full ? trackedHeroes() : []).forEach((id) => {
    const d = S.p.heroes[id];
    const c = h("a", "panel hcard");
    c.href = "#/hero/" + id;
    const ok = d.goals.filter((g) => g.ok === true).length;
    const hd = add(h("div", "hd"), img("heroes", id, "himg"), h("h3", null, heroName(id)));
    hd.lastChild.style.margin = "0";
    const dl = h("dl");
    const row = (k, v) => add(dl, h("dt", null, k), h("dd", "num", v));
    row("Игры", d.games);
    row("Винрейт", pct(d.wins, d.decided ?? d.games));
    row("Последние 10", d.last10[1] ? `${d.last10[0]} из ${d.last10[1]} (${pct(d.last10[0], d.last10[1])})` : "—");
    row("GPM, последние 10", fmt(d.avg.last10.gpm, 0));
    row("Целей выполнено", `${ok} из ${d.goals.length}`);
    add(c, hd, dl);
    sec.append(c);
  });
  if (full) root.append(sec);
  const rec = h("section", "panel");
  rec.style.marginTop = "16px";
  rec.append(h("h2", null, "Последние 20 игр"));
  const strip = h("div", "strip");
  S.p.matches.slice(0, 20).forEach((x) => {
    const a = link("#/match/" + x.id, x.win == null ? "?" : x.win ? "В" : "П", x.win == null ? "" : x.win ? "w" : "l");
    a.title = `${heroName(x.hero)}, ${outcomeText(x.win)}, ${dt(x.t)}`;
    a.setAttribute("aria-label", a.title);
    strip.append(a);
  });
  add(rec, strip, h("p", "note", "В — победа, П — поражение; последняя игра слева."));
  root.append(rec);
  if (!full) root.append(detailInvite("Рейтинг по лобби, винрейт и карточки героев."));
  return root;
}

/* ---------- Герой ---------- */
function heroTabs(cur) {
  const t = h("nav", "tabs");
  t.setAttribute("aria-label", "Герои");
  trackedHeroes().forEach((id) => {
    const a = link("#/hero/" + id, null);
    a.append(img("heroes", id, "himg sm"), heroName(id));
    if (id === cur) a.setAttribute("aria-current", "page");
    t.append(a);
  });
  return t;
}
function viewHero(id) {
  const d = S.p.heroes[id];
  const root = h("div");
  root.append(heroTabs(id));
  if (!d) return add(root, state("По этому герою нет данных."));
  const bn = S.bench && S.bench.heroes[id], cfg = S.c.cfg_heroes[id] || {};
  const body = h("div");
  body.style.marginTop = "16px";
  const full = detailed();
  body.append(add(h("div", "hero-head"), img("heroes", id, "himg lg"), add(h("div"), h("h1", null, heroName(id)),
    h("p", "muted num", `${d.games} игр, винрейт ${pct(d.wins, d.decided ?? d.games)}, последние 10: ${d.last10[0]} из ${d.last10[1]}`))));
  const gp = h("section", "panel");
  gp.style.marginTop = "16px";
  gp.append(h("h2", null, "Цели"));
  const deathsMax = d.goals.find((g) => g.key === "d")?.target ?? 4;
  const rows = d.goals.map((g) => {
    const target = g.key === "d" ? deathsMax : g.target;
    const gap = Number.isFinite(g.value) && Number.isFinite(target) ? Math.abs(g.value - target) : null;
    return { g, target, gap, rel: gap != null && target ? gap / Math.abs(target) : Infinity };
  });
  // В работе одна цель — невыполненная, до которой ближе всего; остальные видны, но не выделены.
  const focus = rows.filter((r) => r.g.ok === false && r.gap != null).sort((a, b) => a.rel - b.rel)[0];
  if (rows.length) gp.append(add(h("div", "goal-head"), h("span", null, "Цель"), h("span", null, "Сейчас"),
    h("span"), h("span", null, "Нужно"), h("span", null, "Состояние")));
  rows.forEach((r) => {
    const { g, target, gap } = r;
    const row = h("div", r === focus ? "goal focus" : "goal");
    const left = gap == null ? "не выполнено" : (g.more ? "осталось " : "нужно меньше на ") + fmt(gap);
    const st = g.ok === true ? ["выполнено", "ok"] : g.ok === false ? [r === focus ? "в работе · " + left : left, "no"]
      : ["нет данных", "na"];
    const sample = g.n == null ? "последние 5" : g.n === 1 ? "по 1 матчу" : `по ${g.n} матчам`;
    const note = g.target_note
      ? ` (${g.target_note})` + (g.norm != null ? ` · ${g.norm_note || P50} ${fmt(g.norm)}` : "")
      : "";
    add(row, h("div", "goal-name", g.label), h("div", "goal-now num", fmt(g.value)), track(g.value, target, "goal-bar"),
      h("div", "goal-to num", fmt(target)), h("div", "st " + st[1], st[0]),
      full ? h("div", "sub num", (g.target_note ? "цель: " : "")
        + `${g.more ? "не меньше" : "не больше"} ${fmt(target)}${note}`
        + ` · сейчас (${sample}) ${fmt(g.value)}`) : null,
      full && g.step_note ? h("div", "sub step", g.step_note) : null);
    gp.append(row);
  });
  body.append(gp);
  if (!full) {
    body.append(detailInvite("Графики по играм, предметы и герои, против которых идёт лучше и хуже."));
    root.append(body);
    return root;
  }
  const ser = d.series.slice(-60), n = ser.length;
  const base = d.series.length - n;
  const ticksFor = (k) => {
    const idx = ser.map((s, i) => (s[k] == null ? -1 : i)).filter((i) => i >= 0);
    if (!idx.length) return [];
    return [idx[0], idx[Math.floor((idx.length - 1) / 2)], idx[idx.length - 1]].filter((v, i, a) => a.indexOf(v) === i)
      .map((i) => ({ x: base + i + 1, label: dshort(ser[i].t) }));
  };
  const pts = (k, unit) => ser.map((s, i) => ({
    x: base + i + 1, y: s[k],
    title: `${dshort(s.t)}: ${fmt(s[k])}${unit || ""}, ${outcomeText(s.win)}`,
  }));
  const charts = h("div", "grid wide");
  charts.style.marginTop = "16px";
  const mk = (title, k, line, extra, unit) => charts.append(chartBox(title, lineChart({
    points: pts(k, unit), lines: line ? [line] : [], xTicks: ticksFor(k), label: title, yMin: k === "d" ? 0 : undefined,
  }), legend([["me", "среднее по 5 играм"], ...(line ? [["pro", line.label + " " + fmt(line.y)]] : []), ...(extra ? [extra] : [])])));
  const gpm = bn && bn.gpm;
  mk("GPM", "gpm", gpm && { y: gpm[0], label: P50 });
  ["10", "20", "30"].forEach((m) => {
    const q = bn && bn.lh && bn.lh[m];
    mk(`Крипы к ${m}-й минуте`, "lh" + m, q && { y: q[0], label: P50 });
  });
  mk("Смерти за игру", "d", { y: deathsMax, label: "личная цель" }, "ниже — лучше");
  const ct = bn && bn.timing && bn.timing[cfg.core];
  mk(`Минута предмета: ${cfg.core ? itemName(cfg.core) : "ключевой"}`, "core",
    ct && { y: ct, label: P50 }, "ниже — лучше", " мин");
  body.append(charts);
  // предметы
  const it = h("section", "panel");
  it.style.marginTop = "16px";
  it.append(h("h2", null, "Предметы"));
  const tb = h("table");
  tb.append(add(h("thead"), add(h("tr"), h("th", null, "Предмет"), ...["Игр", "Винрейт", "Ср. минута"].map((x) => h("th", "r", x)))));
  const tbd = h("tbody");
  d.items.forEach(([k, g, w, m]) => tbd.append(add(h("tr"),
    add(h("td"), add(h("span", "cell"), img("items", k, "iimg"), h("span", null, itemName(k)))),
    h("td", "r", g), h("td", "r", pct(w, g)), h("td", "r", fmt(m)))));
  tb.append(tbd);
  it.append(add(h("div", "tbl-wrap"), tb));
  body.append(it);
  // матчапы
  const mu = d.matchups.filter((x) => x[1] >= 2).map((x) => ({ id: x[0], g: x[1], w: x[2], r: x[2] / x[1] }));
  const worst = [...mu].sort((a, b) => a.r - b.r || b.g - a.g).slice(0, 5);
  const best = [...mu].filter((x) => !worst.includes(x)).sort((a, b) => b.r - a.r || b.g - a.g).slice(0, 5);
  const grid = h("div", "grid wide");
  grid.style.marginTop = "16px";
  [["Худшие враги", worst], ["Лучшие враги", best]].forEach(([t, list]) => {
    const p = h("section", "panel");
    p.append(h("h2", null, t));
    if (!list.length) p.append(h("p", "muted", "Пока мало игр: нужно минимум 2 против одного героя."));
    else {
      const tt = h("table");
      tt.append(add(h("thead"), add(h("tr"), h("th", null, "Герой"), h("th", "r", "Игр"), h("th", "r", "Винрейт"))));
      const b = h("tbody");
      list.forEach((x) => b.append(add(h("tr"), add(h("td"), heroCell(x.id)), h("td", "r", x.g),
        h("td", "r " + (x.r >= 0.5 ? "win" : "loss"), pct(x.w, x.g)))));
      tt.append(b);
      p.append(add(h("div", "tbl-wrap"), tt));
    }
    grid.append(p);
  });
  body.append(grid);
  root.append(body);
  return root;
}

/* ---------- Матчи ---------- */
function flagCount(m) {
  const c = h("span", "fc");
  if (m.lite || !m.flags) return h("span", "muted", "—");
  ["bad", "warn", "good", "info"].forEach((s) => {
    const n = m.flags.filter((f) => f.sev === s).length;
    if (n) { const b = h("b", s, n); b.title = SEV[s] + ": " + n; c.append(b); }
  });
  return c.childNodes.length ? c : h("span", "muted", "—");
}
function viewMatches(q) {
  const root = h("div", "matches-page");
  root.append(h("h1", null, "Матчи"));
  if (S.server && own()) root.append(matchImportPanel(true));
  if (!S.p.matches.length) {
    return add(root, state("Матчей пока нет. Проверьте, что общедоступная история матчей включена в Dota 2."));
  }
  const hid = q.get("h") || "", rk = q.get("r") === "1";
  const fl = h("div", "filters");
  fl.setAttribute("role", "group");
  fl.setAttribute("aria-label", "Фильтры матчей");
  const mkf = (key, text, hh, rr, on) => {
    const p = [];
    if (hh) p.push("h=" + hh);
    if (rr) p.push("r=1");
    const a = link("#/matches" + (p.length ? "?" + p.join("&") : ""), text);
    a.id = "match-filter-" + key;
    if (on) a.setAttribute("aria-current", "true");
    return a;
  };
  fl.append(mkf("all", "Все герои", "", rk, !hid));
  trackedHeroes().forEach((id) => fl.append(mkf("hero-" + id, heroName(id), id, rk, hid === id)));
  fl.append(h("span", "muted", "·"), mkf("ranked", "Только рейтинг", hid, !rk, rk));
  const list = S.p.matches.filter((m) => (!hid || String(m.hero) === hid) && (!rk || m.ranked));
  root.append(add(h("div", "matches-toolbar"), fl,
    h("p", "muted matches-count num", `Показано ${list.length} из ${S.p.matches.length}`)));
  if (!list.length) return add(root, state("Под фильтр ничего не подошло. Сбросьте фильтр: «Все герои»."));
  const full = detailed();
  if (full) root.append(h("p", "muted matches-legend", "Флаги: красный — плохо, оранжевый — внимание, зелёный — хорошо, синий — справка."));
  const tb = h("table");
  const heads = [["Дата"], ["Герой"], ["Итог"], ["KDA", "r"], ...(full ? [["Время", "r hide-s"], ["Крипы / дены", "r"],
    ["GPM", "r hide-s"], ["Рейтинг"], ["Флаги"]] : []), ["Действие", "match-action"]];
  tb.append(add(h("thead"), add(h("tr"), ...heads.map(([t, c]) => h("th", c, t)))));
  const b = h("tbody");
  list.forEach((m) => {
    const tr = h("tr", "click");
    const href = "#/match/" + m.id;
    tr.addEventListener("click", (event) => {
      if (event.target.closest("a") || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      location.hash = href;
    });
    const review = link(href, "Разбор", "match-review-link");
    review.setAttribute("aria-label", ["Разбор матча", heroName(m.hero),
      Number.isFinite(m.t) ? dt(m.t, true) : null, outcomeText(m.win)].filter(Boolean).join(", "));
    add(tr, add(h("td"), link(href, dt(m.t)), full ? h("div", "muted replay-label", replayLabel(m)) : null),
      add(h("td"), heroCell(m.hero)),
      h("td", m.win == null ? "muted" : m.win ? "win" : "loss", outcomeText(m.win)),
      h("td", "r", [m.k, m.d, m.a].map((n) => fmt(n)).join("/")),
      ...(full ? [h("td", "r hide-s", dur(m.dur)),
        h("td", "r", [m.lh, m.dn].map((n) => fmt(n)).join(" / ")), h("td", "r hide-s", m.gpm),
        add(h("td"), m.ranked ? h("span", "badge rk", "рейтинг") : h("span", "muted", "—")),
        add(h("td"), flagCount(m))] : []), add(h("td", "match-action"), review));
    b.append(tr);
  });
  tb.append(b);
  root.append(add(h("div", "tbl-wrap tall"), tb));
  if (!full) root.append(detailInvite("Длительность, крипы, GPM, рейтинг и отметки разбора по каждому матчу."));
  return root;
}

/* ---------- Матч ---------- */
function aiArm(key, arm) {
  const box = h("div", "ai");
  box.append(h("h3", null, "Вариант " + key));
  if (arm?.model) box.append(h("div", "muted", [arm.model, arm.prompt].filter(Boolean).join(" · ")));
  if (!arm) return add(box, h("p", "muted", "Разбора по этому варианту нет."));
  if (!arm.ok) return arm.score == null ? add(box, h("p", "muted", "Вариант пока не готов."))
    : add(box, h("p", "loss", "Вариант не прошёл проверку ответа."),
      h("p", "num", "Оценка: " + fmt(arm.score, 2)));
  const o = arm.out || {};
  box.append(h("p", "num", "Оценка: " + fmt(arm.score, 2)));
  if (o.abstain) box.append(h("p", "muted", "Вариант воздержался от разбора."));
  if (o.summaryRu) box.append(h("p", "words", o.summaryRu));
  if (o.goals && o.goals.length) {
    const ul = h("ul");
    o.goals.forEach((g) => ul.append(add(h("li"),
      add(h("p"), h("span", "rule", g.ruleId), h("b", null, g.actionRu)), h("p", "muted words", g.whyRu))));
    box.append(ul);
  }
  const ck = h("div", "checks");
  Object.entries(arm.checks || {}).forEach(([k, v]) => ck.append(h("span", v ? "p" : "f", (v ? "✓ " : "✗ ") + k)));
  if (ck.childNodes.length) box.append(ck);
  return box;
}
/* ---------- Разбор своим ключом ---------- */
const LKEY = { key: "dt_ai_key", prov: "dt_ai_prov", res: "dt_ai_local:", detail: "dt_detail" };
let aiKey = "";
const PROV = {
  gemini: { name: "Google Gemini", url: "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    help: "https://aistudio.google.com/apikey" },
  groq: { name: "Groq", url: "https://api.groq.com/openai/v1/chat/completions", help: "https://console.groq.com/keys" },
};
const NUM_RE = /\d+(?:[.,]\d+)?/g;
// Как в Python: ровно посередине округляем к чётному.
const roundTenth = (n) => Math.abs(n % 1) === 0.25 ? Math.trunc(n * 10) / 10 : Number(n.toFixed(1));
const replyNumber = (n) => roundTenth(Number(n.replace(",", ".")));
const METRICS = { deaths: "смерт[а-яё]*", kills: "(?:убийств|килл)[а-яё]*",
  assists: "(?:ассист|помощ)[а-яё]*", gpm: "gpm", last_hits: "крип[а-яё]*" };
function lsGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function lsSet(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* приватный режим */ } }
function numbersIn(v, acc) {
  if (typeof v === "boolean" || v == null) return acc;
  if (typeof v === "number") {
    acc.add(roundTenth(v));
    acc.add(Math.abs(v % 2) === 0.5 ? Math.trunc(v) : Number(v.toFixed(0)));
  } else if (typeof v === "string") (v.match(NUM_RE) || []).forEach((n) => acc.add(replyNumber(n)));
  else if (Array.isArray(v)) v.forEach((x) => numbersIn(x, acc));
  else if (typeof v === "object") Object.values(v).forEach((x) => numbersIn(x, acc));
  return acc;
}
function validNumbers(texts, facts) {
  const known = numbersIn(facts, new Set([5, 10, 15, 20, 25, 30]));
  if (texts.some((t) => (t.match(NUM_RE) || []).some((n) => !known.has(replyNumber(n))))) return false;
  const gpm = facts.flags?.find((f) => f.id === "R-GPM");
  const gold = facts.flags?.find((f) => f.id === "R-GOLDSRC")?.ev;
  const norm = gpm?.ev?.baseline ?? Number(gpm?.text?.match(/\((\d+)\)/)?.[1]);
  const keysLh = ["lh10", "lh20", "lh30"];
  const total = facts.flags?.find((f) => f.id === "R-CSTOTAL")?.ev;
  const carry = facts.flags?.find((f) => f.id === "R-CARRY");
  const enemyLh = carry?.ev?.enemy_lh ?? Number(carry?.text?.match(/(\d+) крипов/)?.[1]);
  const extra = { deaths: [facts.baseline?.deaths_last10, facts.pro?.deaths_win, facts.pro?.deaths_loss],
    gpm: [norm, gold?.kill_gpm, gold?.farm_gpm],
    last_hits: [...keysLh.map((k) => facts[k]), ...keysLh.flatMap((k) => facts.pro?.[k] || []),
      enemyLh, total?.pro_p50, total?.pro_p75] };
  return Object.entries(METRICS).every(([key, word]) => {
    const before = new RegExp("(" + NUM_RE.source + ")\\s+" + word + "(?![a-zа-яё])", "gi");
    const after = new RegExp("(?<![a-zа-яё])" + word + "\\s*[:=]?\\s*(" + NUM_RE.source + ")", "gi");
    const valid = numbersIn([facts[key], ...(extra[key] || [])], new Set());
    return texts.every((t) => [...t.matchAll(before), ...t.matchAll(after)]
      .every((m) => valid.has(replyNumber(m[1]))));
  });
}
// Те же критичные проверки, что в tracker/ai.py.
function checkReply(raw, facts) {
  const c = { json: 0, schema: 0, rule_ids: 0, numbers: 0, length: 0, priority: 0, result: 0 };
  let out;
  try { out = JSON.parse(raw); if (!out || typeof out !== "object" || Array.isArray(out)) throw 0; c.json = 1; } catch { return { c, out: null }; }
  const goals = out.goals, allowed = new Set(facts.allowed_rule_ids || []);
  let ok = typeof out.summaryRu === "string" && Array.isArray(goals) && typeof out.abstain === "boolean";
  ok = ok && goals.every((g) => g && ["ruleId", "actionRu", "whyRu"].every((k) => typeof g[k] === "string" && g[k]));
  ok = ok && (out.abstain ? goals.length === 0 : goals.length >= 1 && goals.length <= 2);
  ok = ok && (out.abstain || allowed.size > 0) && (!allowed.size || !out.abstain);
  c.schema = ok ? 1 : 0;
  if (!ok) return { c, out };
  const ids = goals.map((g) => g.ruleId);
  c.rule_ids = ids.every((i) => allowed.has(i)) && new Set(ids).size === ids.length ? 1 : 0;
  const texts = [out.summaryRu, ...goals.flatMap((g) => [g.actionRu, g.whyRu])];
  c.numbers = +validNumbers(texts, facts);
  c.length = +([...out.summaryRu].length <= 220
    && goals.every((g) => [...g.actionRu].length <= 140 && [...g.whyRu].length <= 200));
  const bad = (facts.flags || []).filter((f) => f.sev === "bad");
  c.priority = +(!bad.length || bad.some((f) => f.id === ids[0]));
  const win = out.summaryRu.search(/побед|выигр/i), loss = out.summaryRu.search(/поражени|проигр/i);
  const [right, wrong] = facts.result === "победа" ? [win, loss] : facts.result === "поражение" ? [loss, win]
    : [-1, win >= 0 ? win : loss];
  c.result = +(wrong < 0 || (right >= 0 && right < wrong));
  return { c, out };
}
let sleep = (sec) => new Promise((done) => setTimeout(done, sec * 1000));
const CHECK_RU = { json: "не JSON", schema: "не та структура", rule_ids: "чужие правила", numbers: "числа не из фактов",
  length: "слишком длинно", priority: "не тот приоритет", result: "перепутан исход" };
// 429 и 5xx — не ошибка: ждём и повторяем тот же запрос (всего 4 попытки, ждать дольше минуты не станем).
async function askModel(prov, key, model, system, user, onStep) {
  const body = { model, temperature: 0.2, response_format: { type: "json_object" },
    messages: [{ role: "system", content: system }, { role: "user", content: user }] };
  if (model.includes("gpt-oss")) body.reasoning_effort = "low";
  const name = PROV[prov].name;
  for (let attempt = 0; ; attempt++) {
    let r;
    try {
      r = await fetch(PROV[prov].url, { method: "POST", body: JSON.stringify(body),
        headers: { Authorization: "Bearer " + key, "Content-Type": "application/json" } });
    } catch { throw new Error(name + " не отвечает или не пускает запросы из браузера"); }
    if (r.status === 401 || r.status === 403) throw new Error("ключ не подошёл (" + r.status + ")");
    if (r.status === 429 || r.status >= 500) {
      const text = await r.text();
      const known = r.status === 429 ? Number(r.headers?.get?.("retry-after"))
        || Number(text.match(/try again in (\d+(?:\.\d+)?)s/)?.[1]) || 0 : 0;
      const wait = r.status === 429 ? (known || 20) + 1 : 3;
      if (wait > 60 || attempt === 3) {
        throw new Error(r.status === 429
          ? "лимит запросов " + name + (known ? ", до сброса " + Math.ceil(known) + " с" : "") + ", попробуйте позже"
          : name + " " + r.status + ": " + text.slice(0, 160));
      }
      onStep(r.status === 429 ? "Лимит запросов " + name + ", жду " + Math.round(wait) + " с…"
        : name + " временно недоступен (" + r.status + "), жду " + wait + " с…");
      await sleep(wait);
      continue;
    }
    if (!r.ok) {
      const text = await r.text();
      // Groq так отвечает, когда модель выдала не JSON: это негодный ответ, а не сбой — пусть повторит analyzeHere.
      if (r.status === 400 && text.includes("json_validate_failed")) return { raw: "", model };
      throw new Error(name + " " + r.status + ": " + text.slice(0, 160));
    }
    const d = await r.json();
    return { raw: d.choices?.[0]?.message?.content || "", model: d.model || model };
  }
}
async function analyzeHere(id, prov, key, res, onStep) {
  const inp = S.aiIn, facts = inp.matches[id];
  for (const [name, arm] of Object.entries(inp.arms)) {
    if (res[name]) continue;
    onStep("Вариант " + name + "…");
    const f = { ...facts };
    if (!arm.playbook) delete f.playbook;
    if (f.baseline?.gpm_last10 != null) {
      f.baseline = { ...f.baseline };
      delete f.baseline.gpm_last10;
    }
    const model = prov === "groq" && arm.model.startsWith("groq:") ? arm.model.slice(5)
      : (inp.fallback || "gemini:gemini-3.1-flash-lite").split(":").slice(1).join(":");
    const t0 = Date.now();
    const system = inp.prompts[arm.prompt];
    // Ответ не прошёл проверку — просим тот же вариант ещё раз, но не больше трёх запросов.
    for (let n = 1; ; n++) {
      const { raw, model: used } = await askModel(prov, key, model, system, JSON.stringify(f), onStep);
      const { c, out } = checkReply(raw, f);
      const failed = Object.keys(c).filter((k) => !c[k]);
      if (!failed.length) {
        res[name] = { ok: true, score: 1, checks: c, out, model: used, prompt: arm.prompt, ms: Date.now() - t0 };
        lsSet(LKEY.res + id, JSON.stringify({ ...localAi(id), [name]: res[name] }));
        break;
      }
      if (n === 3) {
        throw new Error("вариант " + name + " не прошёл проверку ответа: " + failed.map((k) => CHECK_RU[k]).join(", "));
      }
      onStep("Вариант " + name + ": ответ не прошёл проверку, пробую ещё раз (" + (n + 1) + " из 3)…");
    }
  }
}
function localAi(id) {
  let res;
  try { res = JSON.parse(lsGet(LKEY.res + id) || "null"); } catch { return {}; }
  return Object.fromEntries(["A", "B"].filter((k) => res?.[k]?.ok && record(res[k].out)).map((k) => [k, res[k]]));
}
// Форма ключа: и на странице матча, и в подвале. run(prov, key, say) — разбор; без него кнопка только сохраняет ключ.
function keyForm(run) {
  const box = h("div", "keyform");
  const sel = h("select");
  Object.entries(PROV).forEach(([k, v]) => { const o = h("option", null, v.name); o.value = k; sel.append(o); });
  sel.value = lsGet(LKEY.prov) || "gemini";
  const inp = h("input");
  inp.type = "password"; inp.autocomplete = "off";
  inp.placeholder = aiKey || lsGet(LKEY.key) ? "можно использовать сохранённый ключ" : "вставьте API-ключ";
  const remember = h("input"); remember.type = "checkbox";
  const btn = h("button", null, run ? "Разобрать" : "Сохранить ключ");
  const msg = h("p", "muted");
  const help = h("p", "note");
  const setHelp = () => { help.textContent = ""; help.append("Бесплатный ключ: ", link(PROV[sel.value].help, PROV[sel.value].name, null, true),
    ". Ключ уходит только в выбранный сервис прямо из вашего браузера; на наш сайт и в репозиторий он не попадает."); };
  setHelp();
  sel.addEventListener("change", setHelp);
  btn.addEventListener("click", async () => {
    const key = inp.value.trim() || aiKey || lsGet(LKEY.key);
    if (!key) { msg.textContent = "Вставьте ключ."; return; }
    aiKey = key;
    lsSet(LKEY.prov, sel.value);
    lsSet(LKEY.key, remember.checked ? key : null);
    if (!run) { msg.textContent = "Ключ сохранён" + (remember.checked ? " в этом браузере." : " до закрытия страницы."); return; }
    btn.disabled = true;
    await run(sel.value, key, (t) => { msg.textContent = t; });
    btn.disabled = false;
  });
  const forget = h("button", "ghost", "Забыть ключ");
  forget.addEventListener("click", () => {
    aiKey = "";
    lsSet(LKEY.key, null);
    inp.value = "";
    inp.placeholder = "вставьте API-ключ";
    remember.checked = false;
    msg.textContent = "";
  });
  add(box, h("p", null, run ? "Разберите катку своим ключом прямо здесь:" : "Ключ для разбора катки своей моделью:"),
    add(h("div", "row"), sel, inp, btn, forget), add(h("label", "muted"), remember, " запомнить ключ в этом браузере"), msg, help);
  return box;
}
function localArms(as, res) {
  const g = h("div", "grid wide");
  g.append(aiArm("A", res.A), aiArm("B", res.B));
  as.append(h("p", "note", "Разбор сделан в вашем браузере вашим ключом и виден только здесь."), g);
}

const quietText = (m) => m.parsed === false
  ? "Предупреждений нет. Для проверки крипов по минутам и таймингов предметов нужен разобранный реплей."
  : "Предупреждений по доступным данным нет.";
const replayLabel = (m) => m.parsed === true ? "Реплей разобран" : "Базовые данные";
// Разбор матча без опубликованного: свой (из этого браузера), «тихий» матч, кнопка «Разобрать» или объяснение, почему нельзя.
function matchAi(as, m, id) {
  const mine = localAi(id), result = h("div");
  const calm = !m.lite && !(m.flags || []).some((x) => x.sev === "bad" || x.sev === "warn");
  const canRun = S.aiIn?.matches?.[id];
  const run = async (prov, key, say) => {
    try { await analyzeHere(id, prov, key, mine, say); } catch (e) { say("Не получилось: " + e.message); }
    show();
  };
  let action = null;
  if (canRun && !(aiKey || lsGet(LKEY.key))) action = keyForm(run);
  else if (canRun) {
    const msg = h("p", "muted"), btn = h("button", null, calm ? "Разобрать всё равно" : "Разобрать");
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      await run(lsGet(LKEY.prov) || "gemini", aiKey || lsGet(LKEY.key), (t) => { msg.textContent = t; });
      btn.disabled = false;
    });
    action = add(h("div"), h("p", null, calm ? "Правила не нашли в этой катке проблем, поэтому сам разбор не появится. Его можно запросить своим ключом:" : "Разбор этой катки можно сделать своим ключом:"), btn, msg);
  }
  function show() {
    result.textContent = "";
    if (mine.A || mine.B) localArms(result, mine);
    else if (calm) result.append(h("p", "words", quietText(m)));
    else if (!action) {
      const cfg = Object.keys(S.c.cfg_heroes || {});
      result.append(h("p", "muted", m.lite || !S.c.cfg_heroes?.[m.hero]
        ? "Разбор делается для героев: " + cfg.map(heroName).join(", ") + "."
        : "Разбор ещё не сделан. Факты для разбора в браузере публикуются только для 15 последних каток."));
    }
    if (mine.A && mine.B) {
      action?.remove();
      if (S.server) result.append(voteBlock(id, mine));
    }
  }
  add(as, result, action);
  show();
}

const FARM_CHECKPOINT = /^R-CS(10|20|30)$/;

function nextMatchGoal(m, concerns) {
  for (const { id, ev } of concerns) {
    if (id === "R-DEATHS" && Number.isFinite(m.d) && m.d > 0) {
      const personal = S.p.heroes?.[m.hero]?.goals?.find((g) => g.key === "d")?.target;
      const target = Number.isInteger(personal) && personal >= 0 && personal < m.d ? personal : m.d - 1;
      return { rule: id, now: m.d, target, text: "Перед входом в драку проверь, какие станы враг уже потратил. "
        + `Закончи следующую игру с числом смертей не больше ${target}.` };
    }
    const minute = FARM_CHECKPOINT.exec(id)?.[1];
    if (minute && Number.isFinite(ev?.pro_p50)) {
      const target = Math.ceil(ev.pro_p50);
      return { rule: id, now: m.lh5?.[minute / 5 - 1], target, text: `Добей хотя бы ${target} крипов к ${minute}-й минуте.` };
    }
    if ((id === "R-CORE" || id === "R-BOOTS") && ev?.item && Number.isFinite(ev.pro_median)) {
      return { rule: id, now: m.buys?.[ev.item], target: ev.pro_median,
        text: `Попробуй собрать ${itemName(ev.item)} не позднее ${fmt(ev.pro_median)} мин.` };
    }
    if (id === "R-GPM" && Number.isFinite(ev?.baseline)) {
      const target = Math.ceil(ev.baseline);
      return { rule: id, now: m.gpm, target, text: `В следующей игре на этом герое попробуй вернуться к своей норме — ${target} GPM.` };
    }
  }
  if (Number.isFinite(m.d)) {
    return { text: `После следующей игры на этом герое сравни число смертей с этой игрой (${fmt(m.d)}).` };
  }
  return { text: "Отметь в следующей игре число добитых крипов к 10-й минуте." };
}

// Разбор по правилам: цель на следующую игру и до трёх наблюдений; только по данным, которые у матча есть.
function reviewOf(m) {
  const farm = m.parsed === true && (m.lh5 || []).some(Number.isFinite);
  const purchases = m.parsed === true && Object.values(m.buys || {}).some(Number.isFinite);
  const flags = (m.flags || []).filter(({ id, text, sev, ev }) => {
    if (!text || !["bad", "warn", "good"].includes(sev)) return false;
    if (id === "R-DEATHS") return Number.isFinite(m.d);
    if (id === "R-GPM") return Number.isFinite(m.gpm);
    const minute = FARM_CHECKPOINT.exec(id)?.[1];
    if (minute) return farm && Number.isFinite(m.lh5[minute / 5 - 1]);
    return purchases && (id === "R-CORE" || id === "R-BOOTS") && Number.isFinite(m.buys[ev?.item]);
  });
  const concerns = [...flags.filter((f) => f.sev === "bad"), ...flags.filter((f) => f.sev === "warn")];
  const findings = [...concerns, ...flags.filter((f) => f.sev === "good")];
  const observed = findings.map((f) => f.id === "R-DEATHS" && Number.isFinite(m.d)
    ? `Смертей за матч — ${fmt(m.d)}.` : f.text);
  if (["k", "d", "a"].some((key) => Number.isFinite(m[key])) && !findings.some((f) => f.id === "R-DEATHS")) {
    const kda = [m.k, m.d, m.a].map((value) => fmt(value)).join("/");
    observed.push(`Убийства / смерти / помощь — ${kda}.`);
  }
  if (Number.isFinite(m.gpm) && !findings.some((f) => f.id === "R-GPM")) {
    observed.push(`Золото в минуту — ${fmt(m.gpm)} GPM.`);
  }
  if (Number.isFinite(m.lh)) observed.push(`Добито крипов за матч — ${fmt(m.lh)}.`);
  return { farm, purchases, observed: observed.slice(0, 3), goal: nextMatchGoal(m, concerns) };
}

// Знак продукта: одна цель, число «сейчас → цель» и полоска, насколько до неё близко.
function goalCard(goal, nowLabel, matchId) {
  if (goal.rule && matchId != null && own()) goalShown(matchId, goal.rule);
  const box = add(h("div", "match-next-goal"), h("h3", null, "Цель на следующую игру"), h("p", "goal-say", goal.text));
  if (Number.isFinite(goal.now) && Number.isFinite(goal.target) && goal.now !== goal.target) {
    box.append(add(h("div", "goal-pair num"),
      add(h("span"), h("b", null, fmt(goal.now)), h("small", null, nowLabel)), h("span", "goal-arrow", "→"),
      add(h("span", "goal-target"), h("b", null, fmt(goal.target)), h("small", null, "цель"))),
    track(goal.now, goal.target, "goal-bar"));
  }
  return box;
}

function matchReview(section, m) {
  const { farm, purchases, observed, goal } = reviewOf(m);
  section.append(goalCard(goal, "в этой игре", m.id));
  if (observed.length) {
    section.append(add(h("ul", "review-observations"), ...observed.map((item) => h("li", null, item))));
    if (!farm || !purchases) {
      const missing = !farm && !purchases ? "Крипы по минутам и тайминги покупок пока недоступны."
        : farm ? "Тайминги покупок пока недоступны." : "Крипы по минутам пока недоступны.";
      section.append(h("p", "note", missing));
    }
  } else section.append(h("p", "muted", "Статистика матча пока недоступна."));
}

function viewMatch(id) {
  const m = S.p.matches.find((x) => String(x.id) === id);
  if (!m) return add(h("div"), state("Матч не найден. Вернитесь к списку матчей."), add(h("p", "state"), link("#/matches", "К списку матчей")));
  const root = h("div", "match-page"), full = detailed();
  const hd = h("section", "panel mhead");
  add(hd, img("heroes", m.hero, "himg lg"),
    add(h("div", "mhead-main"), h("h1", null, heroName(m.hero)),
      add(h("p", "mhead-meta"), h("span", "res " + (m.win == null ? "muted" : m.win ? "win" : "loss"), outcomeText(m.win)),
        h("span", "muted num", dt(m.t, true)), m.ranked ? h("span", "badge rk", "рейтинг") : h("span", "badge", "обычная"),
        full ? h("span", "muted replay-label", replayLabel(m)) : null)));
  const sec = (t) => { const s = h("section", "panel"); s.style.marginTop = "16px"; s.append(h("h2", null, t)); root.append(s); return s; };
  if (!full) {
    const line = [[m.k, m.d, m.a].some(Number.isFinite) ? [m.k, m.d, m.a].map((n) => fmt(n)).join(" / ") : null,
      m.dur == null ? null : dur(m.dur), Number.isFinite(m.gpm) ? fmt(m.gpm) + " GPM" : null].filter(Boolean);
    if (line.length) hd.lastChild.append(h("p", "muted num mhead-line", line.join(" · ")));
    root.append(hd);
    matchReview(sec("Разбор матча"), m);
    root.append(detailInvite("Все числа, график крипов, покупки, предметы врагов и разбор ИИ."),
      add(h("div", "links"), link("#/matches", "К списку матчей")));
    return root;
  }
  const f = h("div", "facts");
  add(f, fact([m.k, m.d, m.a].map((n) => fmt(n)).join("/"), "убийства / смерти / помощь"), fact(dur(m.dur), "длительность"),
    fact([m.lh, m.dn].map((n) => fmt(n)).join(" / "), "крипы / дены"), fact([m.gpm, m.xpm].map((n) => fmt(n)).join(" / "), "GPM / XPM"),
    m.party ? fact(m.party, "размер группы") : null, m.rank ? fact(medal(m.rank), "медаль (OpenDota)") : null,
    goldFact(m), m.ec ? fact([m.lh, m.ec.lh].map((n) => fmt(n)).join(" / "), `крипы: ты / ${heroName(m.ec.hero)}`) : null,
    m.ec && m.nw ? fact(`${kfmt(m.nw)} / ${kfmt(m.ec.nw)}`, `нетворс: ты / ${heroName(m.ec.hero)}`) : null);
  hd.append(f);
  root.append(hd);
  matchReview(sec("Разбор матча"), m);
  if (m.lite) {
    root.append(add(h("section", "panel"), h("p", "muted", "Для этого матча сохранены только базовые данные.")));
  } else {
    const fs = sec("Флаги");
    if (!m.flags || !m.flags.length) fs.append(h("p", "muted", "Флагов нет."));
    (m.flags || []).forEach((x) => fs.append(add(h("div", "flag " + x.sev), h("b", null, SEV[x.sev] + ": "), x.text)));
    if (m.parsed && m.lh5 && m.lh5.length) {
      const bn = S.bench && S.bench.heroes[m.hero];
      const pts = m.lh5.map((y, i) => ({ x: (i + 1) * 5, y, title: `${(i + 1) * 5}-я минута: ${y} крипов` }));
      const pro = [10, 20, 30].filter((x) => Number.isFinite(bn?.lh?.[x]?.[0]) && x <= pts.length * 5)
        .map((x) => ({ x, y: bn.lh[x][0] }));
      const ticks = pts.filter((p) => p.x % 10 === 0).map((p) => ({ x: p.x, label: p.x + " мин" }));
      const cs = sec("Крипы по минутам");
      cs.append(legend([["me", "ты"], ...(pro.length ? [["pro", P50]] : [])]),
        lineChart({ points: pts, series: { name: P50, points: pro }, labels: [10, 20, 30], xTicks: ticks, ma: false,
          label: "Крипы по минутам", yMin: 0 }));
      if (pro.length) cs.append(h("p", "note", "Медиана профи — турнирные игры на этом герое: половина профи к этой минуте добивает больше."));
    }
    const buys = Object.entries(m.buys || {}).sort((a, b) => a[1] - b[1]);
    if (buys.length) {
      const ps = sec("Покупки по минутам");
      const ic = h("div", "icons");
      const dis = Object.fromEntries((m.dis || []).map((x) => [x.from, x]));
      buys.forEach(([k, t]) => {
        const x = dis[k];
        const tail = !x ? "" : x.to ? ` · возможный компонент для ${itemName(x.to)} к ${Math.round(x.min)}-й` : " · отсутствует в итоговом инвентаре";
        ic.append(iconFig(k, fmt(t) + " мин" + tail));
      });
      ps.append(ic);
    }
  }
  const its = sec("Итоговые предметы");
  const ic = h("div", "icons");
  (m.items || []).forEach((k) => ic.append(iconFig(k)));
  its.append(m.items && m.items.length ? ic : h("p", "muted", "Нет данных."));
  if (m.en && m.en.length) {
    const es = sec("Враги и их предметы");
    m.en.forEach((e) => {
      const r = h("div", "enemy");
      const icons = h("div", "icons");
      ((m.eni || {})[e] || []).forEach((k) => icons.append(iconFig(k)));
      add(r, heroCell(e), icons);
      es.append(r);
    });
  }
  // Необязательное сравнение вариантов ИИ.
  const ai = S.ai, rec = ai && ai.matches && ai.matches[id];
  const extra = add(h("details", "panel match-ai"), h("summary", null, "Дополнительный разбор ИИ (A/B)"));
  extra.style.marginTop = "16px";
  const as = h("div", "match-ai-content");
  extra.append(as);
  root.append(extra);
  const quiet = rec && (rec._skip || ["A", "B"].every((k) => rec[k] && rec[k].ok && rec[k].out && rec[k].out.abstain));
  const hasArm = rec && ["A", "B"].some((k) => rec[k] && rec[k].ok);
  if (quiet) as.append(h("p", "words", quietText(m)));
  else if (hasArm) {
    const g = h("div", "grid wide");
    g.append(aiArm("A", rec.A), aiArm("B", rec.B));
    as.append(g);
    // Пара не готова: катку можно разобрать своим ключом, не дожидаясь повтора на сервере.
    if (!pairId(rec) && (S.aiIn?.matches?.[id] || Object.keys(localAi(id)).length)) matchAi(as, m, id);
  } else matchAi(as, m, id);
  const pair = pairId(rec);
  if (!quiet && pair && !S.server) {
    const vv = voteFor(id, rec);
    const vt = h("div", "votes");
    vt.style.marginTop = "12px";
    if (vv) vt.append(h("span", null, "Ваш голос: " + (vv === "=" ? "равны" : "вариант " + vv)));
    else vt.append(h("span", "muted", "Какой разбор лучше?"));
    [["A", "Вариант A"], ["B", "Вариант B"], ["=", "Равны"]].forEach(([k, t]) => {
      const title = encodeURIComponent(["vote", id, k, pair].join(" "));
      const u = "https://github.com/" + REPO + "/issues/new?title=" + title;
      vt.append(link(u, t, null, true));
    });
    as.append(vt);
  }
  const ls = h("div", "links");
  ls.style.marginTop = "16px";
  add(ls, link("https://www.opendota.com/matches/" + id, "OpenDota", null, true), link("https://www.dotabuff.com/matches/" + id, "Dotabuff", null, true), link("#/matches", "К списку матчей"));
  root.append(ls);
  return root;
}

/* ---------- Драфт ---------- */
function draftName(id) {
  const rec = S.draft.heroes[id];
  return rec ? rec[0] : heroName(id);
}
function draftHeroCell(id) {
  const s = h("span", "cell");
  if (S.c.heroes[id]) s.append(img("heroes", id, "himg"));
  s.append(h("span", null, draftName(id)));
  return s;
}
function draftStats(kind, hid, eid) {
  return ((S.draft[kind] || {})[hid] || {})[eid] || [0, 0];
}
function draftDelta(hid, eid) {
  const cached = S.draft.deltas?.[hid]?.[eid];
  if (Number.isFinite(cached)) return cached;
  // Совместимость с draft.json, опубликованным до добавления deltas.
  const me = draftStats("me", hid, eid), pro = draftStats("pro", hid, eid);
  return (me[1] + 0.3 * pro[1] + 5) / (me[0] + 0.3 * pro[0] + 10) - 0.5;
}
function draftPct(value) {
  return (value >= 0 ? "+" : "") + fmt(value * 100, 1) + " %";
}
// Сколько своих игр стоит за оценкой героя против этих врагов: от этого зависит, насколько ей верить.
function draftTrust(hid, enemies) {
  const own = enemies.reduce((sum, eid) => sum + draftStats("me", hid, eid)[0], 0);
  if (!own) return { own, text: "только профи", title: "Своих игр против этих героев нет: оценка только по играм профи." };
  if (own < 5) return { own, text: "мало своих игр", title: "Своих игр против этих героев: " + own + ". Оценка в основном по играм профи." };
  return { own, text: "своих игр: " + own, title: "Оценка по твоим играм и играм профи." };
}
const draftTone = (value) => (Math.abs(value) < 0.005 ? "" : value > 0 ? " win" : " loss");
function viewDraft(q) {
  const root = h("div", "draft-page");
  root.append(h("h1", null, "Драфт"));
  if (!S.draft || !S.draft.heroes) return add(root, state("Данных драфта пока нет: файл draft.json появится после ближайшего обновления."));
  const ids = draftPool();
  if (!ids.length) return add(root, state("Добавьте героев в пул, чтобы получить рекомендации."));
  const full = detailed();
  const heroIds = Object.keys(S.draft.heroes || {});
  const names = heroIds.map((id) => [draftName(id).trim().toLocaleLowerCase("ru"), id])
    .sort((x, y) => x[0].localeCompare(y[0], "ru"));
  const byName = new Map(names);
  let enemies = [...new Set((q.get("e") || "").split(",").filter((id) => S.draft.heroes[id]))].slice(0, 5);
  let heroChoice = ids.includes(q.get("h")) ? q.get("h") : null;  // null — смотрим лучшего

  root.append(h("p", "muted draft-lead", "Отметь героев врага — скажу, кого из твоих брать и что собрать."));
  const form = h("section", "panel draft-form");
  const slots = h("div", "draft-slots");
  slots.setAttribute("role", "list");
  slots.setAttribute("aria-label", "Герои врага");
  const input = h("input");
  input.id = "draft-enemy";
  input.type = "text";
  input.setAttribute("list", "draft-heroes");
  input.autocomplete = "off";
  const label = h("label", null, "Добавить врага");
  label.htmlFor = input.id;
  const datalist = h("datalist");
  datalist.id = "draft-heroes";
  names.forEach(([, id]) => {
    const option = h("option");
    option.value = draftName(id);
    datalist.append(option);
  });
  const clear = h("button", "draft-clear", "Очистить");
  clear.type = "button";
  const hint = h("p", "note draft-hint");
  hint.setAttribute("role", "status");
  add(form, slots, add(h("div", "draft-add"), add(h("div", "draft-field"), label, input), clear), datalist, hint);
  const out = h("div", "draft-results");
  root.append(form, out);

  function syncUrl() {
    const parts = [];
    if (enemies.length) parts.push("e=" + enemies.join(","));
    if (heroChoice) parts.push("h=" + heroChoice);
    history.replaceState(null, "", "#/draft" + (parts.length ? "?" + parts.join("&") : ""));
  }
  function update() {
    syncUrl();
    drawSlots();
    refresh();
  }
  // Точное имя добавляется сразу (выбор из списка), по Enter — первое имя, которое начинается с набранного или содержит его.
  function addEnemy(text, loose) {
    const typed = text.trim().toLocaleLowerCase("ru");
    if (!typed || enemies.length >= 5) return false;
    let id = byName.get(typed);
    if (!id && loose) {
      const free = names.filter(([, hid]) => !enemies.includes(hid));
      id = (free.find(([name]) => name.startsWith(typed)) || free.find(([name]) => name.includes(typed)) || [])[1];
    }
    if (!id) {
      if (loose) hint.textContent = "Героя «" + text.trim() + "» не нашёл. Выбери имя из списка.";
      return false;
    }
    if (enemies.includes(id)) {
      hint.textContent = draftName(id) + " уже среди врагов.";
      input.value = "";
      return false;
    }
    enemies.push(id);
    input.value = "";
    update();
    return true;
  }
  input.addEventListener("input", () => { addEnemy(input.value, false); });
  input.addEventListener("change", () => { addEnemy(input.value, false); });
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    addEnemy(input.value, true);
  });
  clear.addEventListener("click", () => {
    input.value = "";
    enemies = [];
    update();
  });

  function drawSlots() {
    slots.textContent = "";
    for (let i = 0; i < 5; i += 1) {
      const id = enemies[i];
      const slot = h("div", "draft-slot" + (id ? "" : " empty"));
      slot.setAttribute("role", "listitem");
      if (id) {
        const remove = h("button", "draft-remove", "×");
        remove.type = "button";
        remove.setAttribute("aria-label", "Убрать: " + draftName(id));
        remove.title = "Убрать";
        remove.addEventListener("click", () => {
          enemies = enemies.filter((eid) => eid !== id);
          update();
        });
        add(slot, S.c.heroes[id] ? img("heroes", id, "draft-portrait") : h("span", "draft-portrait noimg", draftName(id).slice(0, 2)),
          h("span", "draft-slot-name", draftName(id)), remove);
      } else add(slot, h("span", "draft-portrait"), h("span", "draft-slot-name", "Враг " + (i + 1)));
      slots.append(slot);
    }
    const left = 5 - enemies.length;
    input.disabled = !left;
    input.placeholder = left ? "Имя героя" : "Все пять врагов указаны";
    clear.disabled = !enemies.length;
    hint.textContent = left ? "Начни печатать и выбери имя из списка. Enter берёт первое совпадение." : "";
  }

  function refresh() {
    out.textContent = "";
    if (!enemies.length) {
      out.append(state("Добавь хотя бы одного героя врага."));
      return;
    }
    const free = ids.filter((id) => !enemies.includes(id));
    if (!free.length) {
      out.append(state("Все герои из твоего пула уже заняты."));
      return;
    }
    const ranking = free.map((id, index) => ({
      id, index, score: enemies.reduce((sum, eid) => sum + draftDelta(id, eid), 0),
    })).sort((a, b) => b.score - a.score || a.index - b.index);
    const best = ranking[0];
    const selected = free.includes(heroChoice) ? heroChoice : best.id;

    // Ответ страницы: кого брать. Золото — как у цели на игру.
    const verdict = h("section", "match-next-goal draft-verdict");
    const trust = draftTrust(best.id, enemies);
    const badge = h("span", "badge", trust.text);
    badge.title = trust.title;
    const say = add(h("div", "draft-verdict-text"), h("h3", null, "Кого брать"),
      h("p", "goal-say", "Бери " + draftName(best.id)),
      add(h("p", "draft-score"), h("b", "num" + draftTone(best.score), draftPct(best.score)),
        h("span", "muted", "преимущество против этих врагов"), badge));
    add(verdict, add(h("div", "draft-verdict-main"),
      S.c.heroes[best.id] ? img("heroes", best.id, "himg lg") : null, say),
    h("p", "note", "Число — на сколько чаще обычного герой побеждает каждого из этих врагов, в сумме. Считается по твоим играм и играм профи; это не шанс победы."));

    const picks = h("section", "panel draft-picks");
    picks.append(h("h2", null, "Твои герои против этого пика"));
    const lo = Math.min(...ranking.map((x) => x.score));
    const hi = Math.max(...ranking.map((x) => x.score));
    const list = h("div", "draft-pick-list");
    list.setAttribute("role", "group");
    list.setAttribute("aria-label", "Герой для разбора");
    ranking.forEach((x) => {
      const row = h("button", "draft-pick" + (x.id === best.id ? " best" : ""));
      row.type = "button";
      row.setAttribute("aria-pressed", String(x.id === selected));
      row.addEventListener("click", () => {
        heroChoice = x.id === best.id ? null : x.id;
        syncUrl();
        refresh();
      });
      add(row, draftHeroCell(x.id));
      if (full) {
        const t = draftTrust(x.id, enemies);
        const b = h("span", "badge", t.text);
        b.title = t.title;
        const bar = h("span", "draft-rating-bar");
        const fill = h("i");
        fill.style.width = (hi === lo ? 100 : ((x.score - lo) / (hi - lo)) * 100) + "%";
        bar.append(fill);
        add(row, b, bar);
      }
      row.append(h("span", "num draft-pick-score" + draftTone(x.score), draftPct(x.score)));
      list.append(row);
    });
    add(picks, list, ranking.length > 1 ? h("p", "note", "Нажми на героя — ниже будут его матчапы и сборка.") : null);

    const matchups = h("section", "panel");
    matchups.append(h("h2", null, draftName(selected) + " против каждого"));
    const order = [...enemies].sort((a, b) => draftDelta(selected, a) - draftDelta(selected, b));
    if (full) {
      const table = h("table", "draft-matchups");
      table.append(add(h("thead"), add(h("tr"), h("th", null, "Герой"), h("th", "r", "Личные матчи"),
        h("th", "r", "Профи"), h("th", "r", "Итог"))));
      const tbody = h("tbody");
      order.forEach((eid) => {
        const delta = draftDelta(selected, eid);
        const me = draftStats("me", selected, eid), pro = draftStats("pro", selected, eid);
        const dangerous = delta <= -0.04;
        const enemy = h("div", "draft-enemy");
        add(enemy, draftHeroCell(eid), dangerous ? h("span", "badge draft-danger-label", "опасен") : null);
        tbody.append(add(h("tr", dangerous ? "draft-danger" : null), add(h("td"), enemy),
          h("td", "r", `${me[1]} / ${me[0]}`), h("td", "r", `${pro[1]} / ${pro[0]}`),
          h("td", "r num" + draftTone(delta), draftPct(delta))));
      });
      table.append(tbody);
      add(matchups, add(h("div", "tbl-wrap"), table), h("p", "note", "Личные матчи и профи: побед / игр."));
    } else {
      const row = h("div", "draft-versus");
      order.forEach((eid) => {
        const delta = draftDelta(selected, eid);
        const dangerous = delta <= -0.04;
        add(row, add(h("div", "draft-versus-cell" + (dangerous ? " danger" : "")),
          S.c.heroes[eid] ? img("heroes", eid, "draft-portrait") : h("span", "draft-portrait noimg", draftName(eid).slice(0, 2)),
          h("span", "draft-slot-name", draftName(eid)),
          h("b", "num" + draftTone(delta), draftPct(delta)),
          dangerous ? h("span", "badge draft-danger-label", "опасен") : null));
      });
      matchups.append(row);
    }

    const active = Object.entries(S.draft.counters || {}).map(([cat, cfg]) => ({
      cfg, enemies: enemies.filter((eid) => ((S.draft.cats || {})[cat] || []).map(String).includes(String(eid))),
    })).filter((x) => x.enemies.length >= x.cfg.min);
    const items = h("section", "panel");
    items.append(h("h2", null, "Что собрать"));
    const core = (S.draft.core || {})[selected] || {};
    const base = h("div", "draft-item-group");
    const baseIcons = h("div", "icons");
    [core.boots, core.core].filter(Boolean).forEach((key) => baseIcons.append(iconFig(key)));
    add(base, baseIcons, h("p", "note words", "Основа"));
    items.append(base);
    active.forEach(({ cfg, enemies: matched }) => {
      const group = h("div", "draft-item-group");
      const icons = h("div", "icons");
      (cfg.items || []).forEach((key) => icons.append(iconFig(key)));
      add(group, icons, h("p", "note words", cfg.why + ": " + matched.map(draftName).join(", ")));
      items.append(group);
    });
    const tips = h("section", "panel");
    tips.append(h("h2", null, "Как играть"));
    const advice = [], seen = new Set(), most = full ? 4 : 3;
    active.forEach(({ cfg }) => {
      const book = (S.draft.playbook || {})[cfg.rule] || {};
      [...(book["*"] || []), ...(book[selected] || [])].forEach((text) => {
        if (!seen.has(text) && advice.length < most) {
          seen.add(text);
          advice.push(text);
        }
      });
    });
    if (advice.length) {
      const ul = h("ul", "draft-tips");
      advice.forEach((text) => ul.append(h("li", "words", text)));
      tips.append(ul);
    } else tips.append(h("p", "muted", "Для этой комбинации советов нет."));
    const extras = h("div", "grid wide");
    add(extras, items, tips);
    add(out, verdict, picks, matchups, extras,
      full ? null : detailInvite("победы и игры по каждому матчапу — твои и у профи, надёжность оценок"));
  }
  drawSlots();
  refresh();
  return root;
}

/* ---------- Кабинет ---------- */
function matchImportPanel(compact = false) {
  const panel = h("section", compact ? "panel match-import match-import-compact" : "panel match-import");
  const title = h("h2", null, "Импорт матчей");
  const updated = Number.isFinite(S.p.updated) ? h("p", "muted", "Данные на странице от " + dt(S.p.updated, true) + ".") : null;
  const latest = S.p.matches[0];
  const lastMatch = Number.isFinite(latest?.t) ? add(h("p"), "Последний матч начался ",
    link("#/match/" + latest.id, dt(latest.t, true)), ".") : null;
  const state = h("p", "muted", "Проверяем состояние импорта…");
  state.setAttribute("role", "status");
  const sync = h("button", "btn", "Обновить матчи");
  const refresh = h("button", "ghost", "Перезагрузить страницу");
  refresh.addEventListener("click", () => location.reload());
  const message = h("p", compact ? "muted match-import-message" : "muted");
  message.setAttribute("role", "status");
  const actions = add(h("div", compact ? "links match-import-actions" : "links"), sync, refresh);
  if (compact) {
    const meta = updated || lastMatch ? add(h("div", "match-import-meta"), updated, lastMatch) : null;
    add(panel, add(h("div", "match-import-info"), title, state, meta), actions, message);
  } else add(panel, title, updated, lastMatch, state, actions, message);
  sync.addEventListener("click", async () => {
    sync.disabled = true;
    try {
      const r = await post("/api/sync");
      message.textContent = r.ok ? "Сбор запущен, обновите страницу через минуту."
        : r.status === 429 ? "Обновлять можно не чаще раза в минуту." : "Не получилось запустить сбор (" + r.status + ").";
    } catch { message.textContent = "Нет связи с сервером."; }
    sync.disabled = false;
  });
  const accountId = S.me.account_id;
  fetch("/api/u/" + accountId + "/status").then((r) => (r.ok ? r.json() : null)).then((j) => {
    if (!j) state.textContent = "Состояние импорта неизвестно.";
    else if (j.error) state.textContent = j.error;
    else if (j.queued) state.textContent = "Идёт сбор матчей из OpenDota.";
    else if (j.followup) state.textContent = "Ждём свежий матч или его реплей из OpenDota.";
    else if (!j.synced) state.textContent = "Первый импорт ещё не завершён.";
    else if (!S.p.matches.length) state.textContent = "OpenDota пока не вернул матчи.";
    else state.textContent = "Последний импорт завершён.";
  }).catch(() => { state.textContent = "Состояние импорта неизвестно."; });
  return panel;
}

function viewAccount() {
  const root = h("div");
  root.append(h("h1", null, "Кабинет"));
  if (!S.me || !own()) {
    const p = h("p", "state");
    if (!S.me) add(p, S.server ? "Чтобы открыть кабинет, " : "Кабинет есть только на сервере DotaImprove.",
      S.server ? link("/auth/steam", "войдите через Steam") : null);
    else add(p, "Это чужая страница. ", link("/u/" + S.me.account_id + "/#/account", "Перейти в свой кабинет"));
    return add(root, p);
  }
  const me = S.me, aid = me.account_id, m = S.p.overview.mmr;
  const panel = (title) => { const s = h("section", "panel"); s.style.marginTop = "16px"; s.append(h("h2", null, title)); root.append(s); return s; };
  const say = (parent) => { const p = h("p", "muted"); parent.append(p); return (t) => { p.textContent = t; }; };
  const pf = panel("Профиль");
  add(pf, add(h("div", "who-name"), avatar(me.avatar, 48), h("b", null, me.name || S.p.profile?.name || "Игрок")),
    h("p", "muted num", [m.medal, m.est != null ? "MMR ≈ " + fmt(m.est, 0) : null].filter(Boolean).join(" · ") || "Медаль неизвестна"),
    h("p", "muted num", "Steam ID: " + me.steam_id),
    add(h("div", "links"), link("https://steamcommunity.com/profiles/" + me.steam_id, "Профиль Steam", null, true),
      link("https://www.opendota.com/players/" + aid, "OpenDota", null, true),
      link("https://www.dotabuff.com/players/" + aid, "Dotabuff", null, true)));
  root.append(matchImportPanel());
  const ap = panel("Приложение для Windows");
  add(ap, add(h("div", "links"), link(DL + "DotaImprove-Setup.cmd", "Скачать установщик", "btn", true),
    link("/link", "Привязать по коду")),
    h("p", "muted", "Запустите установщик, привяжите Steam и нажмите «Настроить Dota». Затем перезапустите игру."));
  ap.append(h("h3", null, "Привязанные устройства"));
  const list = h("div");
  ap.append(list);
  const devMsg = say(ap);
  let left = 0;
  const none = () => { if (!left) list.append(h("p", "muted", "Устройств нет.")); };
  for (const d of me.devices || []) {
    left++;
    const row = h("div", "row"), b = h("button", null, "Отвязать");
    b.addEventListener("click", async () => {
      try {
        const r = await post("/api/device/revoke", { id: d.id });
        if (!r.ok) throw new Error(r.status);
        row.remove();
        left--;
        none();
      } catch { devMsg("Не получилось отвязать устройство."); }
    });
    add(row, h("span", null, d.name), h("span", "muted num", "привязано " + dt(d.created, true)), b);
    list.append(row);
  }
  none();
  add(panel("Ключ для разбора"), keyForm(null));
  visibilityPanel(panel(t("vis.title", "Кто видит мой профиль")));
  poolPanel(panel(t("pool.title", "Мои герои")));
  dataPanel(panel(t("data.title", "Мои данные")));
  const out = h("button", "btn", "Выйти"), outMsg = h("p", "muted");
  out.addEventListener("click", async () => {
    try {
      const r = await post("/api/logout");
      if (!r.ok) throw new Error(r.status);
      location.assign("/");
    } catch { outMsg.textContent = "Не удалось выйти, попробуйте ещё раз."; }
  });
  add(panel("Аккаунт"), out, outMsg);
  return root;
}

// Строка сообщения внизу блока: [элемент, функция «показать текст»].
function note() {
  const p = h("p", "muted");
  p.setAttribute("role", "status");
  return [p, (text) => { p.textContent = text; }];
}
// Сохранение настроек кабинета: сервер возвращает обновлённого пользователя, его и запоминаем.
async function saveMe(path, body) {
  const r = await put(path, body);
  if (!r.ok) throw new Error(r.status);
  const j = await r.json();
  if (record(j?.user)) S.me = { ...S.me, ...j.user };
  return S.me;
}

const VIS = [["public", "vis.public", "Все"], ["link", "vis.link", "По ссылке"], ["private", "vis.private", "Только я"]];
function visibilityPanel(box) {
  const hint = h("p", "muted"), share = h("p");
  const row = h("div", "choice"), [line, msg] = note();
  const paint = () => {
    const v = S.me.visibility || "public";
    row.childNodes.forEach((b) => b.setAttribute("aria-pressed", String(b.value === v)));
    hint.textContent = v === "public" ? t("vis.public.hint", "Страницу с вашими матчами может открыть любой.")
      : v === "link" ? t("vis.link.hint", "Страницу видите вы и те, кому вы дали ссылку.")
        : t("vis.private.hint", "Страницу видите только вы и ваше приложение.");
    share.textContent = "";
    if (v === "link" && S.me.share) {
      const url = (location.origin || "") + S.me.share;
      add(share, t("vis.share", "Ссылка: "), link(url, url));
    }
  };
  for (const [value, key, text] of VIS) {
    const b = h("button", null, t(key, text));
    b.type = "button";
    b.value = value;
    b.addEventListener("click", async () => {
      msg("");
      try { await saveMe("/api/me/settings", { visibility: value }); } catch {
        msg(t("vis.fail", "Не получилось сохранить, попробуйте ещё раз."));
      }
      paint();
    });
    row.append(b);
  }
  add(box, row, hint, share, line);
  paint();
}

const heroLabel = (id, names) => names?.[id]?.name || S.c.heroes[id]?.[0] || "#" + id;
function poolPanel(box) {
  const now = h("p"), actions = h("div", "links"), pick = h("div", "hero-pick"), [line, msg] = note();
  const size = S.me.limits?.pool_size || 8;
  let names = null;
  const paint = () => {
    const pool = Array.isArray(S.me.pool) ? S.me.pool : [];
    const manual = pool.some((p) => p.source === "manual");
    now.textContent = (manual ? t("pool.manual", "Свой список: ")
      : t("pool.auto", "Подбираем сами — до 5 героев, на которых вы чаще играли за 60 дней: "))
      + (pool.length ? pool.map((p) => heroLabel(p.hero_id, names)).join(", ") : t("pool.empty", "появятся после импорта матчей."));
    actions.textContent = "";
    const edit = h("button", null, t("pool.edit", "Выбрать своих"));
    edit.addEventListener("click", open);
    actions.append(edit);
    if (manual) {
      const auto = h("button", "ghost", t("pool.reset", "Вернуть автоподбор"));
      auto.addEventListener("click", () => save([]));
      actions.append(auto);
    }
  };
  async function save(heroes) {
    msg("");
    try {
      await saveMe("/api/me/heroes", { heroes });
      pick.textContent = "";
      msg(t("pool.saved", "Сохранено. Цели по новым героям появятся после следующего импорта."));
    } catch { msg(t("pool.fail", "Не получилось сохранить список героев.")); }
    paint();
  }
  async function open() {
    msg("");
    let cat;
    try {
      const r = await fetch("/api/catalog");
      cat = r.ok ? await r.json() : null;
    } catch { cat = null; }
    if (!record(cat?.heroes) || !Object.keys(cat.heroes).length) {
      return msg(t("pool.nocat", "Список героев сейчас недоступен, попробуйте позже."));
    }
    names = cat.heroes;
    const chosen = new Set((S.me.pool || []).filter((p) => p.source === "manual").map((p) => String(p.hero_id)));
    pick.textContent = "";
    const ids = Object.keys(names).sort((a, b) => heroLabel(a, names).localeCompare(heroLabel(b, names)));
    for (const id of ids) {
      const label = h("label"), box2 = h("input");
      box2.type = "checkbox";
      box2.checked = chosen.has(id);
      box2.addEventListener("change", () => {
        if (box2.checked && chosen.size >= size) {
          box2.checked = false;
          return msg(t("pool.max", "Можно выбрать не больше {n} героев.").replace("{n}", size));
        }
        if (box2.checked) chosen.add(id); else chosen.delete(id);
        msg("");
      });
      add(label, box2, " " + heroLabel(id, names));
      pick.append(label);
    }
    const ok = h("button", "btn", t("pool.save", "Сохранить"));
    ok.addEventListener("click", () => save([...chosen].map((id) => ({ hero_id: Number(id) }))));
    pick.append(ok);
  }
  add(box, now, actions, pick, line);
  paint();
}

function dataPanel(box) {
  const exp = h("div", "links"), del = h("div", "links"), [line, msg] = note();
  const paintExport = () => {
    exp.textContent = "";
    const e = S.me.export;
    const b = h("button", null, t("data.export", "Скачать мои данные"));
    b.addEventListener("click", async () => {
      msg("");
      try {
        const r = await post("/api/me/export");
        if (!r.ok) throw new Error(r.status);
        S.me.export = (await r.json()).export || { ...S.me.export, queued: true };
        msg(t("data.queued", "Готовим архив. Обновите страницу через минуту — здесь появится ссылка."));
        paintExport();
      } catch (err) {
        msg(String(err.message) === "429" ? t("data.often", "Архив можно запросить не чаще трёх раз в час.")
          : t("data.fail", "Не получилось запросить архив."));
      }
    });
    exp.append(b);
    if (e?.ready) exp.append(link("/api/me/export.zip", t("data.zip", "Архив готов — скачать (до {date})").replace("{date}", dt(e.until, true))));
    if (e?.queued) exp.append(h("span", "muted", e.ready ? t("data.wait2", "Новый архив готовится…") : t("data.wait", "Архив готовится…")));
  };
  const paintDelete = () => {
    del.textContent = "";
    const b = h("button", "ghost", t("del.button", "Удалить аккаунт"));
    b.addEventListener("click", () => {
      del.textContent = "";
      const yes = h("button", "btn", t("del.yes", "Да, удалить")), no = h("button", "ghost", t("del.no", "Отмена"));
      no.addEventListener("click", paintDelete);
      yes.addEventListener("click", async () => {
        msg("");
        try {
          const r = await post("/api/me/delete");
          if (!r.ok) throw new Error(r.status);
          const j = await r.json();
          del.textContent = "";
          add(del, h("p", null, t("del.done", "Аккаунт и все данные будут стёрты {date}. "
            + "Передумали — просто войдите через Steam до этого срока.").replace("{date}", dt(j.purge, true))), link("/auth/steam", t("del.login", "Войти и отменить")));
        } catch { msg(t("del.fail", "Не получилось удалить аккаунт, попробуйте ещё раз.")); }
      });
      add(del, h("p", null, t("del.ask", "Удалить аккаунт? Матчи, цели, разборы и привязки приложений сотрутся через 7 дней. "
        + "Вы сразу выйдете на всех устройствах.")), yes, no);
    });
    del.append(b);
  };
  add(box, h("p", "muted", t("data.hint", "Архив со всем, что сервис хранит о вас: матчи, цели, разборы, голоса. Ссылка живёт сутки.")), exp);
  if (S.me.deleted) {
    const undo = h("button", "btn", t("del.undo", "Отменить удаление"));
    undo.addEventListener("click", async () => {
      try {
        const r = await post("/api/me/undelete");
        if (!r.ok) throw new Error(r.status);
        S.me.deleted = null;
        undo.remove();
        msg(t("del.undone", "Удаление отменено."));
      } catch { msg(t("del.fail2", "Не получилось отменить удаление.")); }
    });
    box.append(undo);
  }
  add(box, del, line);
  paintExport();
  paintDelete();
}

/* ---------- A/B ---------- */
function pairId(rec) {
  const { A, B } = rec || {};
  return A?.ok && B?.ok && A.spec && A.model && A.spec === B.spec && A.model === B.model ? rec._pair : null;
}
function voteFor(id, rec) {
  const vote = S.votes?.votes?.[id], pair = pairId(rec);
  return pair && vote?.pair === pair ? vote.value : null;
}

// A/B в режиме сервера: опубликованного эксперимента нет, сравниваются разборы игрока своим ключом.
function serverAb(root) {
  const exp = S.aiIn?.exp, sv = S.sv;
  root.append(h("p", "muted num", "Эксперимент " + (exp || "—") + ": два варианта разбора катки, оба строятся вашим ключом в браузере."));
  const arms = h("div", "grid wide");
  ["A", "B"].forEach((k) => {
    const a = S.aiIn?.arms?.[k] || {};
    arms.append(add(h("section", "panel"), h("h2", null, "Вариант " + k),
      h("p", "muted words", "Промпт: " + (a.prompt || "—")), h("p", "muted words", "Модель: " + (a.model || "—"))));
  });
  root.append(arms);
  if (!sv) return add(root, add(h("p", "state"), link("/auth/steam", "Войдите через Steam, чтобы голосовать и видеть счёт")));
  const mine = Object.entries(sv.votes).filter(([, v]) => !exp || v.exp === exp);
  const score = (title, c) => add(h("section", "panel"), h("h2", null, title),
    add(h("div", "facts"), fact(c.A || 0, "вариант A"), fact(c.B || 0, "вариант B"), fact(c["="] || 0, "равны")));
  const my = { A: 0, B: 0, "=": 0 };
  mine.forEach(([, v]) => { if (v.value in my) my[v.value]++; });
  const sc = h("div", "grid wide");
  sc.style.marginTop = "16px";
  add(sc, score("Ваши голоса", my), score("Все игроки", sv.totals[exp] || {}));
  root.append(sc);
  const sec = h("section", "panel");
  sec.style.marginTop = "16px";
  sec.append(h("h2", null, "Ваши голоса по матчам"));
  if (!mine.length) sec.append(h("p", "muted", "Вы ещё не голосовали. Откройте катку с предупреждениями, нажмите «Разобрать» и выберите лучший вариант."));
  else {
    const byId = new Map(S.p.matches.map((x) => [String(x.id), x]));
    const tb = h("table");
    tb.append(add(h("thead"), add(h("tr"), h("th", null, "Матч"), h("th", null, "Герой"), h("th", null, "Голос"))));
    const b = h("tbody");
    mine.sort((x, y) => (byId.get(y[0])?.t || 0) - (byId.get(x[0])?.t || 0)).forEach(([id, v]) => {
      const m = byId.get(id);
      b.append(add(h("tr"), add(h("td"), link("#/match/" + id, m ? dt(m.t) : id)),
        add(h("td"), m ? heroCell(m.hero) : "—"), h("td", null, voteText(v.value))));
    });
    tb.append(b);
    sec.append(add(h("div", "tbl-wrap tall"), tb));
  }
  root.append(sec);
  return root;
}

function viewAb() {
  const root = h("div");
  root.append(h("h1", null, "A/B-эксперимент разборов"));
  const old = Object.values(S.votes?.votes || {}).filter((v) => ["A", "B", "="].includes(v)).length;
  if (old) root.append(h("p", "muted", "старые голоса без привязки к паре: " + old));
  const ai = S.ai;
  if (S.server && !ai?.experiment) return serverAb(root);
  if (!ai || !ai.experiment) return add(root, state("Данных эксперимента пока нет: разборы ещё не публиковались."));
  const ex = ai.experiment;
  const cohort = ai.cohorts?.[0];
  if (!cohort) return add(root, state("Сопоставимых опубликованных пар пока нет."));
  const byId = new Map(S.p.matches.map((x) => [String(x.id), x]));
  const ids = cohort.matches.filter((id) => byId.has(id) && pairId(ai.matches?.[id]))
    .sort((a, b) => byId.get(b).t - byId.get(a).t);
  const votes = {A: 0, B: 0, "=": 0};
  for (const id of ids) {
    const value = voteFor(id, ai.matches[id]);
    if (value in votes) votes[value]++;
  }
  const arms = h("div", "grid wide");
  arms.style.marginTop = "16px";
  ["A", "B"].forEach((k) => {
    const a = (ex.arms || {})[k] || {}, t = (cohort.totals || {})[k] || {};
    const p = h("section", "panel");
    add(p, h("h2", null, "Вариант " + k), h("div", "facts",),);
    const f = p.lastChild;
    add(f, fact(fmt(t.score, 2), "средняя оценка"), fact(t.n == null ? "—" : t.n, "матчей с разбором"), fact(t.abstain == null ? "—" : t.abstain, "воздержался"),
      fact(votes[k], "голосов"));
    add(p, h("p", "muted words", "Промпт: " + (a.prompt || "—")), h("p", "muted words", "Модель: " + cohort.model));
    arms.append(p);
  });
  const group = cohort.parsed ? "разобранные реплеи" : "матчи без полного разбора реплея";
  root.append(h("p", "muted num", "Эксперимент " + ex.id + " · " + cohort.rv + " · " + group
    + " · Голосов «равны»: " + votes["="]), arms);
  const sec = h("section", "panel");
  sec.style.marginTop = "16px";
  sec.append(h("h2", null, "Матчи"));
  if (!ids.length) sec.append(h("p", "muted", "Пока нет разобранных матчей."));
  else {
    const tb = h("table");
    tb.append(add(h("thead"), add(h("tr"), h("th", null, "Матч"), h("th", null, "Герой"), h("th", "r", "A"), h("th", "r", "B"), h("th", null, "Голос"))));
    const b = h("tbody");
    const sc = (a) => (a ? (!a.ok ? "ошибка" : a.out && a.out.abstain ? "воздерж." : fmt(a.score, 2)) : "—");
    ids.forEach((id) => {
      const mm = byId.get(id), r = ai.matches[id], v = voteFor(id, r);
      b.append(add(h("tr"), add(h("td"), link("#/match/" + id, mm ? dt(mm.t) : id)), add(h("td"), mm ? heroCell(mm.hero) : "—"),
        h("td", "r", sc(r.A)), h("td", "r", sc(r.B)), h("td", null, v ? (v === "=" ? "равны" : v) : "—")));
    });
    tb.append(b);
    sec.append(add(h("div", "tbl-wrap tall"), tb));
  }
  root.append(sec);
  return root;
}

/* ---------- каркас ---------- */
function setNav(route) {
  const nav = document.getElementById("nav");
  nav.textContent = "";
  const first = trackedHeroes()[0];
  if (S.idx.players.length > 1) {
    const select = h("select", "player-picker");
    select.setAttribute("aria-label", "Игрок");
    S.idx.players.forEach((player) => {
      const option = h("option", null, player.name);
      option.value = String(player.account_id);
      select.append(option);
    });
    select.value = String(S.player.account_id);
    select.addEventListener("change", () => {
      const url = new URL(location.href);
      url.searchParams.set("player", select.value);
      location.assign(url.href);
    });
    nav.append(select);
  }
  const full = detailed();
  [["home", "#/", "Обзор"], ["hero", first ? "#/hero/" + first : "#/hero", "Герои"], ["matches", "#/matches", "Матчи"],
    ["draft", "#/draft", "Драфт"], full || route === "ab" ? ["ab", "#/ab", "A/B"] : null].filter(Boolean).forEach(([k, href, t]) => {
    const a = link(href, t);
    if (k === route || (k === "matches" && route === "match")) a.setAttribute("aria-current", "page");
    nav.append(a);
  });
  const toggle = detailButton("Подробно", "detail-toggle");
  toggle.title = full ? "Сейчас показано всё. Нажмите, чтобы оставить только итог и цель."
    : "Сейчас только итог и цель. Нажмите, чтобы показать числа, графики и разбор ИИ.";
  nav.append(toggle);
  const acct = document.getElementById("acct");
  acct.textContent = "";
  if (!S.server) return;
  if (!S.me) return acct.append(link("/auth/steam", "Войти через Steam"));
  const a = link(own() ? "#/account" : "/u/" + S.me.account_id + "/#/account", "");
  add(a, avatar(S.me.avatar, 24), h("span", null, S.me.name || "Кабинет"));
  acct.append(a);
}
function render(moveFocus = false, keepScroll = false) {
  const app = document.getElementById("app");
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  const q = new URLSearchParams(qs || "");
  const seg = path.split("/").filter(Boolean);
  const route = seg[0] || "home";
  const oldFocusId = document.activeElement?.id;
  const filterId = route === "matches" && oldFocusId?.startsWith("match-filter-") ? oldFocusId : null;
  let view;
  try {
    setNav(route);
    if (route === "hero") view = viewHero(seg[1] || trackedHeroes()[0]);
    else if (route === "matches") view = viewMatches(q);
    else if (route === "match") view = viewMatch(seg[1]);
    else if (route === "draft") view = viewDraft(q);
    else if (route === "ab") view = viewAb();
    else if (route === "account") view = viewAccount();
    else view = viewHome();
  } catch (e) {
    console.error(e);
    view = state("Не удалось построить страницу: " + e.message + ". Обновите страницу.", true);
  }
  app.textContent = "";
  app.append(view);
  visit(route);
  if (!keepScroll) window.scrollTo(0, 0);
  const name = S.p.profile?.name;
  document.title = "DotaImprove — " + (name ? name + " — " : "") + ({ hero: "герой", matches: "матчи", match: "матч",
    draft: "драфт", ab: "A/B", account: "кабинет" }[route] || "обзор");
  if (moveFocus) {
    const target = (filterId && document.getElementById(filterId)) || app;
    target.focus({ preventScroll: true });
  }
}
function footer() {
  const f = document.getElementById("foot");
  f.textContent = "";
  const p = S.p;
  f.append(h("p", null, "Обновлено " + dt(p.updated || S.idx.updated, true)));
  if (!detailed()) return;
  add(f, h("p", null, "Источник: OpenDota" + (S.bench ? "; эталоны профи: " + S.bench.source : "")),
    h("p", null, "Версия правил: " + (p.rules_version || "—")));
  const toggle = h("button", "ghost", "Ключ для разбора");
  let form = null;
  toggle.addEventListener("click", () => { if (form) { form.remove(); form = null; } else { form = keyForm(null); f.append(form); } });
  add(f, add(h("p"), toggle));
}
async function init() {
  const app = document.getElementById("app");
  await loadMe();
  try {
    S.idx = await getJson("index.json");
    const players = S.idx?.players;
    if (!Array.isArray(players) || !players.length || !players.every(
      (player) => Number.isSafeInteger(player?.account_id) && player.account_id > 0)) {
      throw new Error("в index.json нет корректного списка игроков");
    }
    const selected = new URLSearchParams(location.search).get("player");
    S.player = players.find((player) => String(player.account_id) === selected) || players[0];
    const optional = (path) => getJson(path, true).catch(() => null);
    [S.p, S.c, S.bench, S.ai, S.votes, S.draft, S.aiIn] = await Promise.all([
      getJson("p" + S.player.account_id + ".json"), getJson("const.json"),
      optional("bench.json"), optional("ai.json"), optional("votes.json"), optional("draft.json"),
      optional("ai_inputs.json"),
    ]);
    if (!Array.isArray(S.p?.matches) || !S.p.matches.every(record)
      || !record(S.p.heroes) || !record(S.p.overview?.mmr)) {
      throw new Error("неполные данные выбранного игрока");
    }
    if (!record(S.c?.heroes) || !record(S.c.items)) throw new Error("неполный справочник героев и предметов");
    if (!record(S.bench?.heroes)) S.bench = null;
    if (!record(S.ai?.matches)) S.ai = null;
    if (!record(S.votes?.votes)) S.votes = null;
    if (!record(S.draft?.heroes)) S.draft = null;
    if (!record(S.aiIn?.matches) || !record(S.aiIn.arms) || !record(S.aiIn.prompts)) S.aiIn = null;
    S.p.matches.sort((a, b) => b.t - a.t);
    footer();
    window.addEventListener("hashchange", () => render(true));
    render();
  } catch (e) {
    console.error(e);
    app.textContent = "";
    const s = state("Не удалось загрузить статистику матчей. Проверьте соединение и ", true);
    s.setAttribute("role", "alert");
    s.append(link(location.pathname + location.search + location.hash, "обновите страницу"), ".");
    app.append(s);
    return;
  }
}
init();
