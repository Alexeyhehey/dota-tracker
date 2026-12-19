"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");

const app = readFileSync(__dirname + "/../../docs/app.js", "utf8").replace(/\r?\ninit\(\);\s*$/, "");
const facts = {
  result: "поражение", deaths: 10, lh20: 20, gpm: 400, allowed_rule_ids: ["R-DEATHS", "R-GPM"],
  flags: [{ id: "R-DEATHS", sev: "bad", text: "10 смертей" }, { id: "R-GPM", sev: "warn", text: "GPM 400" }],
};
const goal = { ruleId: "R-DEATHS", actionRu: "Вступай в драку после контроля.", whyRu: "Было 10 смертей." };
const reply = { summaryRu: "Поражение.", goals: [goal], abstain: false };

class Element {
  constructor(tag) {
    this.tag = tag;
    this.childNodes = [];
    this.style = {};
    this.events = {};
    this.value = "";
    this.checked = false;
  }
  get lastChild() { return this.childNodes.at(-1); }
  get textContent() { return this.childNodes.map((n) => n.textContent ?? n).join(""); }
  set textContent(text) {
    Element.log.push(String(text));
    this.childNodes = [String(text)];
  }
  append(...nodes) {
    for (const node of nodes) if (node instanceof Element) node.parent = this;
    this.childNodes.push(...nodes);
  }
  remove() { this.parent.childNodes = this.parent.childNodes.filter((n) => n !== this); }
  setAttribute(k, v) { (this.attrs ??= {})[k] = v; }
  get classList() {
    const names = () => new Set(String(this.className || "").split(" ").filter(Boolean));
    const save = (set) => { this.className = [...set].join(" "); };
    return {
      contains: (c) => names().has(c),
      remove: (c) => { const set = names(); set.delete(c); save(set); },
      toggle: (c) => { const set = names(); const on = !set.has(c); if (on) set.add(c); else set.delete(c); save(set); return on; },
    };
  }
  addEventListener(event, fn) { this.events[event] = fn; }
  focus(options) { this.focusOptions = options; this.focused = (this.focused || 0) + 1; }
  contains(node) { return [...this.walk()].includes(node); }
  *walk() {
    yield this;
    for (const node of this.childNodes) if (node instanceof Element) yield* node.walk();
  }
}

Element.log = [];

// api: ответы сервера по ключу «МЕТОД /путь»: { status, json }; незаданные пути — 404, как на статическом сайте
function setup(responses = [], api = {}) {
  const stored = new Map([["dt_detail", "1"]]);  // тесты по умолчанию смотрят подробный вид; простой — stored.delete
  Element.log.length = 0;
  const localStorage = {
    getItem: (k) => stored.get(k),
    setItem: (k, v) => stored.set(k, v),
    removeItem: (k) => stored.delete(k),
  };
  const foot = new Element("footer");
  const byId = { foot };
  const document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag),
    title: "", handlers: {}, addEventListener(type, fn) { this.handlers[type] = fn; }, getElementById: (id) => id.startsWith("match-filter-")
      ? find(byId.app, (node) => node.id === id) : (byId[id] ??= new Element(id)) };
  const location = { hash: "", pathname: "/", assigned: [], reloads: 0, assign(url) { this.assigned.push(url); },
    reload() { this.reloads++; } };
  const requests = [], calls = [];
  const fetch = async (url, req) => {
    if (url.startsWith("/api/") || url.startsWith("/catalog/") || url.startsWith("/u/")) {
      const method = req?.method || "GET";
      calls.push({ url, method, body: req?.body ? JSON.parse(req.body) : null });
      let r = api[method + " " + url] || { status: 404 };
      if (Array.isArray(r)) r = r.length > 1 ? r.shift() : r[0];   // список ответов: по одному на запрос, последний повторяется
      return { ok: (r.status || 200) < 400, status: r.status || 200, json: async () => r.json };
    }
    requests.push(req);
    const next = responses.shift();
    if (next instanceof Error) throw next;
    if (next?.status) return { ok: false, status: next.status, headers: { get: () => next.retryAfter ?? null },
      text: async () => next.body || "" };
    return { ok: true, json: async () => ({ model: "фактическая", choices: [{ message: { content: next } }] }) };
  };
  const history = { urls: [], replaceState(_state, _title, url) { this.urls.push(url); } };
  const load = new Function("document", "localStorage", "fetch", "location", "history",
    app + "\nreturn { S, viewMatch, viewMatches, viewAb, viewHome, viewHero, viewAccount, viewDraft, setNav, render, loadMe, " +
    "checkReply, footer, closeness, RU, EN, t, tn, viewLegal, viewImport, viewJoin, startPanel, heroBuild, poolWithPos, " +
    "setNavLight, routeParts, TERMS_VERSION, pickLang, useLang, setLang, langSwitch, getLang: () => LANG, fmt, dt, dshort, gfmt, pct, " +
    "setSleep: (f) => { sleep = f; } };");
  const ui = load(document, localStorage, fetch, location, history);
  const delays = [];
  ui.setSleep(async (sec) => { delays.push(sec); });
  const arm = { model: "groq:configured", prompt: "v1" };
  ui.S.idx = { players: [{ account_id: 7 }] };
  ui.S.p = { matches: [{ id: 1, hero: 67, win: false, parsed: true, flags: [{ sev: "warn", text: "GPM 400" }] }],
    heroes: {}, overview: { mmr: {} } };
  ui.S.c = { heroes: { 67: ["Spectre"], 8: ["Juggernaut"] }, items: {}, cfg_heroes: { 67: {}, 8: {} } };
  ui.S.aiIn = { matches: { 1: facts }, exp: "e1", arms: { A: arm, B: arm }, prompts: { v1: "Промпт" } };
  ui.S.player = { account_id: 7 };
  return { ...ui, stored, requests, foot, delays, calls, location, byId, document, history };
}

const find = (root, predicate) => [...root.walk()].find(predicate);
const button = (root, text) => find(root, (n) => n.tag === "button" && n.textContent === text);
const click = (root, text) => button(root, text).events.click();
const password = (root) => find(root, (n) => n.type === "password");

test("Полоска цели: достигнутая — полная, направление «не меньше»/«не больше» учитывается", () => {
  const { closeness, S, viewHero, stored } = setup();
  stored.delete("dt_detail");                         // простой вид: только таблица целей
  assert.equal(closeness(57, 50, true), 100);        // крипы 57 из 50 — выполнено, не 88 %
  assert.equal(closeness(40, 50, true), 80);
  assert.equal(closeness(3, 4, false), 100);          // смертей 3 при «не больше 4»
  assert.equal(closeness(5, 4, false), 80);
  assert.equal(closeness(0, 4, false), 100);
  assert.equal(closeness(6, 4), 67);                  // без направления — куда двигаться от now
  assert.equal(closeness(39, 50), 78);
  S.p.heroes[67] = { games: 5, wins: 3, decided: 5, last10: [3, 5], goals: [
    { key: "lh10", more: true, value: 57, target: 50, ok: true, label: "Крипы к 10-й минуте" },
    { key: "d", more: false, value: 5.2, target: 4, ok: false, label: "Смертей за игру" }] };
  const bars = [...viewHero("67").walk()].filter((n) => /goal-bar/.test(n.className || ""));
  assert.deepEqual(bars.map((b) => b.childNodes[0].style.width), ["100%", "77%"]);
  assert.ok(bars[0].classList.contains("done"), bars[0].className);
  assert.ok(!bars[1].classList.contains("done"), bars[1].className);
});

test("Разбор без ключа выводит три наблюдения и одну измеримую цель до остальных разделов", () => {
  const { S, viewMatch, requests } = setup();
  S.p.heroes[67] = { goals: [{ key: "d", target: 4 }] };
  Object.assign(S.p.matches[0], { k: 2, d: 9, a: 5, gpm: 380, lh: 175, lh5: [10, 21, 45, 101],
    flags: [{ id: "R-CS10", sev: "warn", text: "Крипы к 10-й — 21.", ev: { pro_p50: 51 } },
      { id: "R-DEATHS", sev: "bad", text: "Девять смертей." },
      { id: "R-GPM", sev: "warn", text: "GPM — 380.", ev: { baseline: 500 } },
      { id: "R-CS20", sev: "good", text: "Четвёртое наблюдение." }] });
  const root = viewMatch("1");
  const review = root.childNodes[1];
  assert.equal(review.childNodes[0].textContent, "Разбор матча");
  assert.equal(review.childNodes[1].childNodes[0].textContent, "Цель на следующую игру");
  assert.equal(review.childNodes[2].childNodes.length, 3);
  assert.match(review.textContent, /Смертей за матч — 9/);
  assert.match(review.textContent, /числом смертей не больше 4/);
  assert.doesNotMatch(review.textContent, /Четвёртое наблюдение/);
  assert.equal(requests.length, 0);
  assert.ok(find(root, (n) => n.tag === "details" && !n.open && /Разбор ИИ/.test(n.textContent)));
});

test("Разбор без реплея использует доступные итоги и пропускает неподтверждённые тайминги", () => {
  const { S, viewMatch } = setup();
  Object.assign(S.p.matches[0], { lite: true, parsed: false, k: 0, d: 2, a: 0, gpm: 345, lh: 48,
    flags: [{ id: "R-CS10", sev: "warn", text: "Крипы к 10-й — 3.", ev: { pro_p50: 51 } }] });
  const review = viewMatch("1").childNodes[1];
  assert.match(review.textContent, /0\/2\/0/);
  assert.match(review.textContent, /345 GPM/);
  assert.match(review.textContent, /матч — 48/);
  assert.match(review.textContent, /тайминги покупок пока недоступны/);
  assert.match(review.textContent, /с этой игрой \(2\)/);
  assert.doesNotMatch(review.textContent, /Крипы к 10-й|51/);
});

test("В06 — ключ остаётся в памяти и забывается даже до перерисовки", async () => {
  const { viewMatch, stored, requests, footer, foot } = setup([new Error("сбой"), new Error("сбой")]);
  let root = viewMatch("1");
  assert.equal(find(root, (n) => n.type === "checkbox").checked, false);
  password(root).value = "test";
  await click(root, "Разобрать");
  assert.equal(stored.has("dt_ai_key"), false);
  root = viewMatch("1");
  await click(root, "Разобрать");
  assert.equal(requests.length, 2);
  stored.set("dt_ai_key", "test");
  footer();
  click(foot, "Ключ для разбора");
  password(foot).value = "test";
  click(foot, "Забыть ключ");
  assert.equal(password(foot).value, "");
  assert.equal(stored.has("dt_ai_key"), false);
  assert.ok(password(viewMatch("1")));
});

test("С11 — повтор после сбоя или плохого ответа дополняет готовый A", async () => {
  for (const failed of [[new Error("сбой")], ["не JSON", "не JSON", "не JSON"]]) {
    const ok = JSON.stringify(reply);
    const { viewMatch, stored, requests } = setup([ok, ...failed, ok]);
    let root = viewMatch("1");
    password(root).value = "test";
    await click(root, "Разобрать");
    assert.match(root.textContent, /фактическая/);
    assert.deepEqual(Object.keys(JSON.parse(stored.get("dt_ai_local:1"))), ["A"]);
    root = viewMatch("1");
    assert.ok(button(root, "Разобрать"));
    await click(root, "Разобрать");
    assert.equal(requests.length, 2 + failed.length);
    assert.deepEqual(Object.keys(JSON.parse(stored.get("dt_ai_local:1"))), ["A", "B"]);
    assert.equal(button(root, "Разобрать"), undefined);
  }
});

const armA = { ok: true, model: "фактическая A", spec: "groq:test", prompt: "v1", out: reply };

test("С08 — старая запись со смешанными моделями не предлагает голосование", () => {
  const { S, viewMatch } = setup();
  S.ai = { matches: { 1: { A: armA, B: { ...armA, model: "фактическая B" }, _pair: "id" } } };
  assert.doesNotMatch(viewMatch("1").textContent, /Какой разбор лучше/);
  S.ai.matches[1].B = armA;
  assert.match(viewMatch("1").textContent, /Какой разбор лучше/);
});

test("С12 — у обоих вариантов показаны фактические модели", () => {
  const { S, viewMatch } = setup();
  S.ai = { matches: { 1: { A: armA, B: { ...armA, model: "фактическая B" } } },
    experiment: { arms: { A: { model: "настроенная" }, B: { model: "настроенная" } } } };
  const root = viewMatch("1");
  const arms = [...root.walk()].filter((n) => n.className === "ai");
  assert.match(arms[0].textContent, /фактическая A/);
  assert.match(arms[1].textContent, /фактическая B/);
});

test("С09 — строковые голоса видны отдельно и не учитываются в итогах", () => {
  const { S, viewAb } = setup();
  S.ai = { matches: { 1: { A: armA, B: armA, _pair: "id" } }, experiment: { id: "test" },
    cohorts: [{ matches: ["1"], model: "фактическая A" }] };
  S.votes = { votes: { 1: "=", 2: "A", 3: "B" } };
  const view = viewAb();
  assert.match(view.textContent, /старые голоса без привязки к паре: 3/);
  assert.match(view.textContent, /Голосов «равны»: 0/);
});

test("С16 — обзор показывает размер выборки MMR лобби", () => {
  const { S, viewHome } = setup();
  S.p.overview.mmr = { lobby_mmr: 3000, lobby_n: 9 };
  assert.match(viewHome().textContent, /по 9 из последних 10 рейтинговых/);
  delete S.p.overview.mmr.lobby_n;
  assert.match(viewHome().textContent, /по рейтинговым матчам/);
});

test("Простой вид по умолчанию: итог и цель, без чисел, графиков и ИИ; «Подробно» возвращает всё", () => {
  const t = setup();
  t.stored.delete("dt_detail");
  global.window = { scrollTo() {} };
  try {
    hero(t.S, [{ key: "lh10", label: "Крипы к 10-й", value: 46, target: 48, more: true, ok: false },
      { key: "lh20", label: "Крипы к 20-й", value: 115, target: 128, more: true, ok: false },
      { key: "d", label: "Смертей", value: 3, target: 4, ok: true }]);
    Object.assign(t.S.p.matches[0], { k: 2, d: 9, a: 5, dur: 1800, gpm: 380, lh5: [10, 21],
      flags: [{ id: "R-CS10", sev: "warn", text: "Крипы к 10-й — 21.", ev: { pro_p50: 50.2 } }] });
    t.S.p.overview.mmr = { lobby_mmr: 3000, lobby_n: 9 };
    const match = t.viewMatch("1");
    assert.match(match.textContent, /Цель на следующую игру.*Добей хотя бы 51 крипов к 10-й минуте/);
    assert.match(find(match, (n) => n.className === "goal-pair num").textContent, /21в этой игре→51цель/);
    assert.match(match.textContent, /2 \/ 9 \/ 5 · 30:00 · 380 GPM/);
    assert.doesNotMatch(match.textContent, /Все наблюдения|Итоговые предметы|Разбор ИИ|OpenDota/);
    assert.ok(button(match, "Показать подробно"));
    const home = t.viewHome();
    assert.match(home.textContent, /Открыть разбор.*Добей хотя бы 51 крипов/);
    assert.doesNotMatch(home.textContent, /Средний MMR лобби|Целей выполнено/);
    const page = t.viewHero("67");
    const rows = [...page.walk()].filter((n) => n.className?.startsWith("goal") && n.tag === "div" && /^goal( focus)?$/.test(n.className));
    assert.deepEqual(rows.map((n) => n.className), ["goal focus", "goal", "goal"]);
    assert.match(rows[0].textContent, /Крипы к 10-й4648в работе · осталось 2/);
    assert.match(rows[1].textContent, /осталось 13/);
    assert.match(rows[2].textContent, /выполнено/);
    assert.doesNotMatch(page.textContent, /GPM|Предметы|Худшие враги|последние 5/);
    const list = t.viewMatches(new URLSearchParams());
    assert.deepEqual(find(list, (n) => n.tag === "thead").childNodes[0].childNodes.map((n) => n.textContent),
      ["Дата", "Герой", "Итог", "KDA", "Действие"]);
    t.location.hash = "#/matches";
    t.render();
    assert.doesNotMatch(t.byId.nav.textContent, /A\/B/);
    const toggle = button(t.byId.tools, "Подробно");
    assert.equal(toggle.attrs["aria-pressed"], "false");
    toggle.events.click();
    assert.equal(t.stored.get("dt_detail"), "1");
    assert.match(t.byId.nav.textContent, /A\/B/);
    assert.equal(button(t.byId.tools, "Подробно").attrs["aria-pressed"], "true");
    assert.match(t.viewMatch("1").textContent, /Итоговые предметы.*Разбор ИИ/);
    button(t.byId.tools, "Подробно").events.click();
    assert.equal(t.stored.get("dt_detail"), undefined);
    assert.doesNotMatch(t.viewMatch("1").textContent, /Итоговые предметы/);
  } finally { delete global.window; }
});

function hero(S, goals) {
  S.p.heroes[67] = { goals, last10: [1, 1], series: [{ t: 0, d: 5 }], items: [], matchups: [] };
}

test("С17 — подпись целей берет размер выборки для каждой минуты", () => {
  const { S, viewHero } = setup();
  hero(S, [{ label: "20-я", n: 2 }, { label: "30-я", n: 1 }, { label: "старая цель" }]);
  const goals = [...viewHero("67").walk()].filter((n) => n.className === "goal");
  assert.match(goals[0].textContent, /по 2 матчам/);
  assert.match(goals[1].textContent, /по 1 матчу/);
  assert.match(goals[2].textContent, /последние 5/);
});

test("Н02 — график смертей использует опубликованную цель и старый запасной порог", () => {
  const { S, viewHero } = setup();
  hero(S, [{ key: "d", target: 6, target_note: "личная цель" }]);
  const graph = () => find(viewHero("67"), (n) => n.className === "panel chart-box" && /Смерти/.test(n.textContent));
  assert.match(graph().textContent, /личная цель 6/);
  delete S.p.heroes[67].goals[0].target;
  assert.match(graph().textContent, /личная цель 4/);
  const goal = find(viewHero("67"), (n) => n.className === "goal");
  assert.match(goal.textContent, /не больше 4/);
});

test("Спокойная катка с фактами: кнопка «Разобрать всё равно» и объяснение, почему разбора нет", () => {
  const { S, viewMatch, stored } = setup();
  stored.set("dt_ai_key", "k1");
  S.p.matches[0].flags = [{ sev: "info", text: "Фарм как у керри" }];
  const text = viewMatch("1").textContent;
  assert.ok(button(viewMatch("1"), "Разобрать всё равно"));
  assert.equal(button(viewMatch("1"), "Разобрать"), undefined);
  assert.match(text, /Правила не нашли в этой катке проблем/);
  S.p.matches[0].flags = [{ sev: "warn", text: "GPM 400" }];
  assert.ok(button(viewMatch("1"), "Разобрать"));
});

test("Н03 — отсутствие предупреждений не объявляется уровнем профи", () => {
  const { S, viewMatch } = setup();
  S.ai = { matches: { 1: { _skip: {} } } };
  assert.match(viewMatch("1").textContent, /Предупреждений по доступным данным нет/);
});

test("Ключ из подвала: в памяти, в localStorage только по галочке, «Забыть ключ» очищает оба места", async () => {
  const { viewMatch, footer, foot, stored } = setup();
  footer();
  click(foot, "Ключ для разбора");
  password(foot).value = "k1";
  await click(foot, "Сохранить ключ");
  assert.equal(stored.has("dt_ai_key"), false);
  assert.ok(button(viewMatch("1"), "Разобрать") && !password(viewMatch("1")));
  find(foot, (n) => n.type === "checkbox").checked = true;
  await click(foot, "Сохранить ключ");
  assert.equal(stored.get("dt_ai_key"), "k1");
  click(foot, "Забыть ключ");
  assert.equal(stored.has("dt_ai_key"), false);
  assert.ok(password(viewMatch("1")));
});

test("Готов один вариант A/B: катку можно доразобрать своим ключом, готовой паре форма не нужна", () => {
  const { S, viewMatch } = setup();
  const ready = { ok: true, score: 1, out: { summaryRu: "Готовый вариант" }, model: "m", spec: "groq:m" };
  S.ai = { matches: { 1: { A: ready } } };
  assert.match(viewMatch("1").textContent, /Готовый вариант/);
  assert.ok(password(viewMatch("1")));
  delete S.aiIn.matches[1];
  assert.equal(password(viewMatch("1")), undefined);
  assert.doesNotMatch(viewMatch("1").textContent, /Разбор ещё не сделан/);
  S.aiIn.matches[1] = {};
  S.ai.matches[1] = { A: ready, B: ready, _pair: "p1" };
  assert.equal(password(viewMatch("1")), undefined);
});

test("Разбор матча: последняя катка без bad и warn и без записи разбора — «тихий» текст", () => {
  const { S, viewMatch } = setup();
  S.p.matches[0].flags = [{ sev: "good", text: "всё хорошо" }];
  delete S.aiIn.matches[1];
  assert.match(viewMatch("1").textContent, /Предупреждений по доступным данным нет/);
  assert.doesNotMatch(viewMatch("1").textContent, /Разбора для этого матча/);
});

test("Разбор матча: с ключом в памяти кнопка без формы, без ключа — форма", async () => {
  const { viewMatch } = setup([new Error("сбой")]);
  let root = viewMatch("1");
  assert.ok(password(root));
  password(root).value = "k1";
  await click(root, "Разобрать");
  root = viewMatch("1");
  assert.ok(button(root, "Разобрать"));
  assert.equal(password(root), undefined);
});

test("Разбор матча: краткая запись или герой вне списка — список героев, иначе — пояснение", () => {
  const { S, viewMatch } = setup();
  delete S.aiIn.matches[1];
  S.p.matches[0].hero = 5;
  assert.match(viewMatch("1").textContent, /Разбор делается для героев: Juggernaut, Spectre./);
  S.p.matches[0] = { id: 1, hero: 67, lite: true };
  assert.match(viewMatch("1").textContent, /Разбор делается для героев/);
  S.p.matches[0] = { id: 1, hero: 67, flags: [{ sev: "bad", text: "x" }] };
  assert.match(viewMatch("1").textContent, /публикуются только для 15 последних каток/);
});

test("Н09 — у формы ключа цвета заданы через переменные в корневом блоке", () => {
  const css = readFileSync(__dirname + "/../../docs/style.css", "utf8");
  const [, palette, rules] = css.match(/^:root\s*\{([^}]*)\}([\s\S]*)$/);
  for (const m of rules.matchAll(/var\((--input-text|--text|--panel|--line)\)/g)) {
    assert.ok(palette.includes(m[1] + ":"));
  }
  assert.doesNotMatch(rules, /#[\da-f]{3,8}\b/i);
});

test("С07 — браузер принимает минуты из playbook, контрольные минуты и округления", () => {
  const { checkReply } = setup();
  const g = { ...goal, actionRu: "Купи Gem к 35-й минуте, проверяй карту каждые 5 минут.",
    whyRu: "У профи предмет на 18-й, точнее 18,2 минуты." };
  const f = { ...facts, playbook: { "R-DEATHS": "Купи Gem к 35-й минуте." }, pro: { core_minute: 18.25 } };
  const { c } = checkReply(JSON.stringify({ ...reply, goals: [g] }), f);
  assert.ok(c.numbers);
});

test("С07 — браузер принимает bad после warn и передаёт опубликованный промпт без подмены", async () => {
  const raw = JSON.stringify(reply);
  const { S, viewMatch, requests, stored } = setup([raw, raw]);
  const prompt = 'Первая — по флагу с sev "bad", если он есть, иначе по "warn".';
  S.aiIn.prompts.v1 = prompt;
  S.aiIn.matches[1] = { ...facts, flags: [...facts.flags].reverse() };
  const root = viewMatch("1");
  password(root).value = "test";
  await click(root, "Разобрать");
  assert.deepEqual(Object.keys(JSON.parse(stored.get("dt_ai_local:1") || "{}")), ["A", "B"]);
  assert.equal(JSON.parse(requests[0].body).messages[0].content, prompt);
});

test("С07 — браузер принимает свой исход перед сравнением с чужим", () => {
  const { checkReply } = setup();
  const f = { ...facts, result: "победа", pro: { deaths_loss: 6.9 } };
  const summary = (summaryRu) => checkReply(JSON.stringify({ ...reply, summaryRu }), f).c.result;
  assert.ok(summary("Победа, хотя у профи в поражениях 6,9 смерти."));
  assert.equal(summary("Поражение, хотя могли победить."), 0);
});

test("С07 — браузер проверяет метрику, исход, приоритет и длину обоснования", () => {
  const { checkReply } = setup();
  const valid = (out) => Object.values(checkReply(JSON.stringify(out), facts).c).every(Boolean);
  assert.ok(valid(reply));
  assert.equal(valid({ ...reply, summaryRu: "Победа." }), false);
  assert.equal(valid({ ...reply, summaryRu: "Добито 400 крипов." }), false);
  for (const g of [{ whyRu: "20 смертей." }, { whyRu: "я".repeat(201) }, { ruleId: "R-GPM" }, { ruleId: "R-OTHER" }]) {
    assert.equal(valid({ ...reply, goals: [{ ...goal, ...g }] }), false);
  }
});

const limit = (text, extra = {}) => ({ status: 429, body: text, ...extra });
const wait15 = '{"error":{"message":"Rate limit reached for model on tokens per minute (TPM): Limit 8000, Used 7397, '
  + 'Requested 2642. Please try again in 15.2925s. Need more tokens?","type":"tokens","code":"rate_limit_exceeded"}}';
const run = async (responses) => {
  const t = setup(responses);
  const root = t.viewMatch("1");
  password(root).value = "test";
  await click(root, "Разобрать");
  return { ...t, root };
};

test("Повтор — 429 ждёт срок из текста ответа и повторяет запрос, обе версии готовы за одно нажатие", async () => {
  const ok = JSON.stringify(reply);
  const { stored, delays, requests, root } = await run([ok, limit(wait15), ok]);
  assert.equal(requests.length, 3);
  assert.equal(delays.length, 1);
  assert.ok(delays[0] >= 16 && delays[0] <= 17);
  assert.deepEqual(Object.keys(JSON.parse(stored.get("dt_ai_local:1"))), ["A", "B"]);
  assert.match(Element.log.join(" | "), /Лимит запросов Google Gemini, жду 16 с/);
  assert.doesNotMatch(root.textContent, /Не получилось/);
});

test("Повтор — 429 без срока ждёт 21 с, срок больше минуты — сразу ошибка с числом", async () => {
  const ok = JSON.stringify(reply);
  let t = await run([limit("нет числа"), ok, ok]);
  assert.deepEqual(t.delays, [21]);
  t = await run([limit("Please try again in 300s")]);
  assert.equal(t.requests.length, 1);
  assert.deepEqual(t.delays, []);
  assert.match(t.root.textContent, /Не получилось.*300/);
});

test("Повтор — заголовок retry-after важнее текста, 5xx ждёт 3 с и конечное число попыток", async () => {
  const ok = JSON.stringify(reply);
  let t = await run([limit(wait15, { retryAfter: "16" }), { status: 503 }, ok, ok]);
  assert.deepEqual(t.delays, [17, 3]);
  t = await run(Array(5).fill({ status: 503, body: "упал" }));
  assert.equal(t.requests.length, 4);
  assert.match(t.root.textContent, /Не получилось: .*503/);
});

test("Повтор — ответ A не прошёл проверку: ровно два запроса по A, готов A", async () => {
  const bad = JSON.stringify({ ...reply, summaryRu: "Поражение, 77 смертей." });
  const ok = JSON.stringify(reply);
  const { stored, requests, root } = await run([bad, ok, ok]);
  assert.equal(requests.length, 3);
  assert.deepEqual(Object.keys(JSON.parse(stored.get("dt_ai_local:1"))), ["A", "B"]);
  assert.match(Element.log.join(" | "), /Вариант A: ответ не прошёл проверку, пробую ещё раз \(2 из 3\)/);
});

test("Повтор — B трижды не прошёл проверку: ошибка с названием проверки, A остался", async () => {
  const bad = JSON.stringify({ ...reply, summaryRu: "Поражение, 77 смертей." });
  const { stored, requests, root } = await run([JSON.stringify(reply), bad, bad, bad]);
  assert.equal(requests.length, 4);
  assert.deepEqual(Object.keys(JSON.parse(stored.get("dt_ai_local:1"))), ["A"]);
  assert.match(root.textContent, /Не получилось: вариант B.*числа не из фактов/);
});

test("Повтор — 400 «модель выдала не JSON» повторяется как негодный ответ, прочие 400 — ошибка", async () => {
  // Тело снято с живого ответа Groq 07.12.2026.
  const notJson = { status: 400, body: '{"error":{"message":"Failed to generate JSON. Please adjust your prompt. '
    + 'See \'failed_generation\' for more details.","type":"invalid_request_error","code":"json_validate_failed"}}' };
  const ok = JSON.stringify(reply);
  let t = await run([ok, notJson, ok]);
  assert.equal(t.requests.length, 3);
  assert.deepEqual(Object.keys(JSON.parse(t.stored.get("dt_ai_local:1"))), ["A", "B"]);
  assert.doesNotMatch(t.root.textContent, /Не получилось/);
  t = await run([{ status: 400, body: '{"error":{"message":"model not found"}}' }, ok]);
  assert.equal(t.requests.length, 1);
  assert.match(t.root.textContent, /Не получилось: .*400.*model not found/);
});

/* ---------- режим сервера: кабинет, вход и выход, голосование ---------- */
const me = { account_id: 7, steam_id: "7656119800000007", name: "Реми", avatar: "https://avatars.steamstatic.com/x.jpg",
  admin: false, devices: [{ id: 5, name: "ПК", created: 1700000000 }, { id: 6, name: "Ноут", created: 1700000100 }] };
const apiMe = (user) => ({ "GET /api/me": { json: { user } } });
const tick = () => new Promise((done) => setImmediate(done));
const links = (root) => [...root.walk()].filter((n) => n.tag === "a").map((n) => [n.textContent, n.href]);

async function server(user, api = {}, responses = []) {
  const t = setup(responses, { ...apiMe(user), "GET /api/votes": { json: { votes: {}, totals: {} } }, ...api });
  await t.loadMe();
  return t;
}
const nav = (t) => { t.setNav("home"); return t.byId.acct; };

test("Тестовый вход (DT_DEV_LOGIN): полоса сверху только при me.dev_login, RU и EN", async () => {
  const t = setup([], { "GET /api/me": { json: { user: null, dev_login: true } } });
  await t.loadMe();
  const bar = t.byId["dev-bar"];
  assert.equal(bar.hidden, false);
  assert.match(bar.textContent, /^Тестовый вход без Steam/);
  t.useLang("en");
  assert.match(bar.textContent, /^Test login without Steam/);
  for (const api of [apiMe(me), {}, { "GET /api/me": { json: { user: me, dev_login: "1" } } }]) {
    const off = setup([], api);   // обычный сервер, статический сайт, не true — полосы нет
    await off.loadMe();
    off.useLang("ru");
    assert.equal(off.byId["dev-bar"].hidden, true);
    assert.equal(off.byId["dev-bar"].textContent, "");
  }
  const html = readFileSync(__dirname + "/../../docs/index.html", "utf8");
  assert.match(html, /<div class="dev-login-bar" id="dev-bar" role="note" hidden><\/div>/);
});

test("Шапка — статический режим: ни входа, ни кабинета, #/account не падает", async () => {
  const t = setup();
  await t.loadMe();
  assert.equal(t.S.server, false);
  assert.equal(nav(t).textContent, "RUEN");  // только переключатель языка: ни входа, ни кабинета
  assert.doesNotMatch(t.viewAccount().textContent, /Выйти|Обновить матчи/);
  assert.equal(t.calls.length, 1);
});

test("Шапка — режим сервера без входа: ссылка «Войти через Steam»", async () => {
  const t = await server(null);
  assert.deepEqual(links(nav(t)), [["Войти через Steam", "/auth/steam"]]);
  assert.match(t.viewAccount().textContent, /войди через Steam/);
});

test("Шапка — со входом: имя ведёт на #/account, на чужой странице — на кабинет по своему id", async () => {
  const t = await server(me);
  assert.deepEqual(links(nav(t)), [["Реми", "#/account"]]);
  assert.ok(find(nav(t), (n) => n.tag === "img" && n.src === me.avatar));
  t.S.player = { account_id: 8 };
  assert.deepEqual(links(nav(t)), [["Реми", "/u/7/#/account"]]);
  assert.match(t.viewAccount().textContent, /чужая страница/);
  assert.deepEqual(links(t.viewAccount()).at(-1), ["Перейти в свой кабинет", "/u/7/#/account"]);
});

test("Шапка — аватар только с адреса Steam", async () => {
  const t = await server({ ...me, avatar: "https://evil.example/a.jpg" });
  assert.equal(find(nav(t), (n) => n.tag === "img"), undefined);
});

test("Кабинет — профиль, устройства, приложение; «Выйти» шлёт POST /api/logout и уходит на /", async () => {
  const t = await server(me, { "POST /api/logout": { json: { ok: true } },
    "GET /api/u/7/status": { json: { synced: 1, queued: true, error: null } } });
  const root = t.viewAccount();
  await tick();
  const text = root.textContent;
  assert.match(text, /Steam ID: 7656119800000007/);
  assert.match(text, /ПК/);
  assert.match(text, /Ноут/);
  assert.match(text, /Идёт сбор/);
  assert.ok(links(root).some(([, u]) => u.endsWith("/stable/DotaImprove-Setup.cmd")));
  assert.ok(links(root).some(([, u]) => u === "https://www.dotabuff.com/players/7"));
  assert.ok(password(root));
  await click(root, "Выйти");
  assert.deepEqual(t.calls.at(-1), { url: "/api/logout", method: "POST", body: null });
  assert.deepEqual(t.location.assigned, ["/"]);
});

test("Кабинет — сбой выхода не уводит со страницы", async () => {
  const t = await server(me, { "POST /api/logout": { status: 500 } });
  const root = t.viewAccount();
  await click(root, "Выйти");
  assert.deepEqual(t.location.assigned, []);
  assert.match(root.textContent, /Не удалось выйти/);
});

test("Кабинет — «Отвязать» шлёт id и убирает строку; последнее устройство — «Устройств нет»", async () => {
  const t = await server(structuredClone(me), { "POST /api/device/revoke": { json: { ok: true } } });
  const root = t.viewAccount();
  await button(root, "Отвязать").events.click();
  assert.deepEqual(t.calls.at(-1), { url: "/api/device/revoke", method: "POST", body: { id: 5 } });
  assert.doesNotMatch(root.textContent, /ПК/);
  assert.match(root.textContent, /Ноут/);
  await button(root, "Отвязать").events.click();
  assert.match(root.textContent, /Устройств нет/);
});

test("Кабинет — отказ сервера оставляет строку устройства", async () => {
  const t = await server(me, { "POST /api/device/revoke": { status: 404 } });
  const root = t.viewAccount();
  await click(root, "Отвязать");
  assert.match(root.textContent, /ПК/);
  assert.match(root.textContent, /Не получилось отвязать/);
});

test("Кабинет — «Обновить матчи»: 200 и 429 дают свои сообщения", async () => {
  const t = await server(me, { "POST /api/sync": { json: { ok: true } } });
  let root = t.viewAccount();
  await click(root, "Обновить матчи");
  assert.match(root.textContent, /Сбор запущен, обнови страницу через минуту/);
  const t2 = await server(me, { "POST /api/sync": { status: 429 } });
  root = t2.viewAccount();
  await click(root, "Обновить матчи");
  assert.match(root.textContent, /не чаще раза в минуту/);
});

test("Матчи отдельно показывают свежесть снимка, дату последней игры и ожидание реплея", async () => {
  const t = await server(me, { "GET /api/u/7/status": { json: { synced: 1700000000, followup: true } } });
  t.S.p.updated = 1700000000;
  t.S.p.matches[0].t = 1699000000;
  t.S.p.matches.push({ id: 2, hero: 67, t: 1698000000, lite: true });
  const root = t.viewMatches(new URLSearchParams());
  await tick();
  assert.match(root.textContent, /Данные на странице от/);
  assert.match(root.textContent, /Последний матч начался/);
  assert.match(root.textContent, /Ждём свежий матч или его реплей/);
  assert.match(root.textContent, /Реплей разобран/);
  assert.match(root.textContent, /Базовые данные/);
  const imports = find(root, (n) => n.className?.includes("match-import-compact"));
  assert.ok(button(imports, "Обновить матчи"));
  assert.ok(button(imports, "Перезагрузить страницу"));
  const rows = find(root, (n) => n.tag === "tbody").childNodes;
  const review = find(rows[0], (n) => n.tag === "a" && n.textContent === "Разбор");
  assert.equal(review.href, "#/match/1");
  assert.match(review.attrs["aria-label"], /Разбор матча, Spectre, .+, Поражение/);
  assert.deepEqual(links(rows[1]).map(([, href]) => href), ["#/match/2", "#/match/2"]);
  rows[0].events.click({ target: { closest: () => review } });
  assert.equal(t.location.hash, "");
  rows[0].events.click({ target: { closest: () => null } });
  assert.equal(t.location.hash, "#/match/1");
});

test("Пустая история подсказывает включить доступ к матчам", () => {
  const { S, viewMatches } = setup();
  S.p.matches = [];
  const root = viewMatches(new URLSearchParams());
  assert.match(root.textContent, /общедоступная история матчей/);
  assert.doesNotMatch(root.textContent, /Под фильтр ничего не подошло/);
});

test("Обзор показывает имя игрока и прямую ссылку на последний матч при наличии истории", () => {
  const { S, viewHome } = setup();
  S.p.profile = { name: "Реми", avatar: "https://avatars.steamstatic.com/x.jpg" };
  S.p.matches.push({ id: 2, hero: 8 });
  const root = viewHome();
  assert.match(root.textContent, /^Реми/);
  assert.equal(links(root).find(([label]) => label === "Открыть разбор")[1], "#/match/1");
  S.p.matches = [];
  assert.doesNotMatch(viewHome().textContent, /Открыть разбор/);
});

test("Смена маршрута фокусирует основную область, а смена фильтра сохраняет фокус на нём", () => {
  const t = setup();
  global.window = { scrollTo() {} };
  try {
    t.location.hash = "#/matches";
    t.render();
    assert.equal(t.byId.app.focusOptions, undefined);
    const original = find(t.byId.app, (node) => node.id === "match-filter-ranked");
    t.document.activeElement = original;
    t.location.hash = original.href;
    t.render(true);
    const updated = find(t.byId.app, (node) => node.id === "match-filter-ranked");
    assert.notEqual(updated, original);
    assert.equal(updated.href, "#/matches");
    assert.deepEqual(updated.focusOptions, { preventScroll: true });
    t.location.hash = "#/match/1";
    t.render(true);
    assert.deepEqual(t.byId.app.focusOptions, { preventScroll: true });
  } finally { delete global.window; }
});

test("Заголовок вкладки — «DotaImprove» и имя игрока; бренд и CSP аватаров в index.html", () => {
  const t = setup();
  global.window = { addEventListener() {}, scrollTo() {} };
  try {
    t.location.hash = "#/ab";
    t.render();
    assert.equal(t.document.title, "DotaImprove — A/B");
    t.S.p.profile = { name: "Реми" };
    t.location.hash = "#/account";
    t.render();
    assert.equal(t.document.title, "DotaImprove — Реми — кабинет");
  } finally { delete global.window; }
  const html = readFileSync(__dirname + "/../../docs/index.html", "utf8");
  assert.match(html, /<title>DotaImprove/);
  assert.match(html, /class="brand"[^>]*>DotaImprove</);
  assert.match(html, /img-src[^;]*https:\/\/avatars\.steamstatic\.com/);
});

const twoArms = (t) => {
  t.stored.set("dt_ai_local:1", JSON.stringify({ A: armA, B: { ...armA, model: "модель B" } }));
  return t.viewMatch("1");
};

test("Голосование — три кнопки, POST /api/vote с match_id, value, exp; «Ваш голос» и смена выбора", async () => {
  const t = await server(me, { "POST /api/vote": { json: { ok: true } } });
  const root = twoArms(t);
  assert.match(root.textContent, /Какой разбор лучше/);
  for (const name of ["Вариант A", "Вариант B", "Равны"]) assert.ok(button(root, name));
  await click(root, "Вариант B");
  const call = t.calls.at(-1);
  assert.equal(call.url, "/api/vote");
  assert.equal(call.body.match_id, 1);
  assert.equal(call.body.value, "B");
  assert.equal(call.body.exp, "e1");
  assert.equal(call.body.models, "фактическая A, модель B");
  assert.match(root.textContent, /Твой голос: вариант B/);
  assert.equal(button(root, "Вариант B").attrs["aria-pressed"], "true");
  await click(root, "Равны");
  assert.match(root.textContent, /Твой голос: равны/);
  assert.equal(button(root, "Вариант B").attrs["aria-pressed"], "false");
  assert.deepEqual(t.S.sv.totals.e1, { A: 0, B: 0, "=": 1 });
});

test("Голосование — сбой запроса: сообщение, выбор не меняется", async () => {
  const t = await server(me, { "POST /api/vote": { status: 500 } });
  const root = twoArms(t);
  await click(root, "Вариант A");
  assert.match(root.textContent, /Не удалось отправить голос/);
  assert.match(root.textContent, /Какой разбор лучше/);
  assert.equal(t.S.sv.votes[1], undefined);
});

test("Голосование — уже сохранённый голос показан сразу", async () => {
  const t = await server(me, { "GET /api/votes": { json: { votes: { 1: { value: "A", exp: "e1" } }, totals: {} } } });
  assert.match(twoArms(t).textContent, /Твой голос: вариант A/);
});

test("Голосование — без входа ссылка на вход, чужая страница тоже, кнопок нет", async () => {
  for (const [user, player] of [[null, 7], [me, 8]]) {
    const t = await server(user);
    t.S.player = { account_id: player };
    const root = twoArms(t);
    assert.deepEqual(links(root).filter(([x]) => /Войди /.test(x)), [["Войди через Steam, чтобы проголосовать", "/auth/steam"]]);
    assert.equal(button(root, "Вариант A"), undefined);
  }
});

test("Голосование — в статическом режиме блока нет", async () => {
  const t = setup();
  await t.loadMe();
  assert.doesNotMatch(twoArms(t).textContent, /Какой разбор лучше|Войдите/);
});

test("Голосование — блок появляется сразу после второго варианта", async () => {
  const ok = JSON.stringify(reply);
  const t = await server(me, {}, [ok, ok]);
  const root = t.viewMatch("1");
  assert.doesNotMatch(root.textContent, /Какой разбор лучше/);
  password(root).value = "test";
  await click(root, "Разобрать");
  assert.ok(button(root, "Вариант A"));
});

test("#/ab в режиме сервера — что сравнивается, счёт и таблица своих голосов", async () => {
  const t = await server(me, { "GET /api/votes": { json: {
    votes: { 1: { value: "B", exp: "e1" }, 9: { value: "A", exp: "old" } },
    totals: { e1: { A: 3, B: 4, "=": 1 } } } } });
  t.S.aiIn.arms = { A: { model: "groq:m", prompt: "v1" }, B: { model: "groq:m", prompt: "v2" } };
  const text = t.viewAb().textContent;
  assert.match(text, /e1/);
  assert.match(text, /Промпт: v2/);
  assert.match(text, /Модель: groq:m/);
  assert.match(text, /Твои голоса.*Все игроки/);
  assert.match(text, /34\s*1|3.*4.*1/);
  assert.match(text, /Spectre/);
  assert.match(text, /вариант B/);
  assert.doesNotMatch(text, /вариант A.*вариант A.*вариант A.*вариант A/);
  assert.doesNotMatch(text, /ai\.json/);
});

test("#/ab — без голосов подсказка, как голосовать; без входа — ссылка на вход", async () => {
  let t = await server(me);
  assert.match(t.viewAb().textContent, /нажми «Разобрать»/);
  t = await server(null);
  assert.ok(links(t.viewAb()).some(([, u]) => u === "/auth/steam"));
});

test("#/ab — статический режим без ai.json: сообщение без имени файла", () => {
  const { viewAb } = setup();
  const text = viewAb().textContent;
  assert.match(text, /Данных эксперимента пока нет/);
  assert.doesNotMatch(text, /ai\.json/);
});

/* ---------- Драфт ---------- */
const DRAFT = {
  heroes: { 67: ["Spectre", "spectre"], 8: ["Juggernaut", "juggernaut"], 93: ["Slark", "slark"], 26: ["Lion", "lion"],
    2: ["Axe", "axe"], 98: ["Timbersaw", "shredder"], 101: ["Skywrath Mage", "skywrath_mage"], 111: ["Oracle", "oracle"] },
  core: { 67: { boots: "power_treads", core: "radiance" }, 8: { boots: "phase_boots", core: "bfury" } },
  hero_order: ["67", "8"],
  me: { 67: { 93: [4, 1] } },
  pro: { 67: { 93: [10, 2], 26: [6, 4] }, 8: { 93: [20, 12] } },
  deltas: { 67: { 93: -0.05, 26: 0.02, 2: 0 }, 8: { 93: 0.03, 26: 0.01, 2: 0 } },
  cats: { invis: [93] },
  counters: { invis: { items: ["dust"], why: "Невидимость", rule: "R-INVIS", min: 1 } },
  playbook: { "R-INVIS": { "*": ["Купи Dust до первой драки."], 67: ["Haunt после пыли."] } },
};
const draftPage = (query, simple = true) => {
  const t = setup();
  if (simple) t.stored.delete("dt_detail");
  t.S.draft = structuredClone(DRAFT);
  const root = t.viewDraft(new URLSearchParams(query));
  return { ...t, root, text: () => root.textContent, input: () => find(root, (n) => n.id === "draft-enemy"),
    byClass: (cls) => [...root.walk()].filter((n) => (n.className || "").split(" ").includes(cls)) };
};

test("Драфт, простой вид: кого брать, без таблиц; выбор героя меняет разбор и адрес", () => {
  const p = draftPage("e=93,26");
  assert.match(p.text(), /Кого брать/);
  assert.match(p.text(), /Бери Juggernaut/);
  assert.match(p.text(), /\+4,0 %/);
  assert.match(p.text(), /только профи/);
  assert.match(p.text(), /это не шанс победы/);
  assert.match(p.text(), /Juggernaut против каждого/);
  assert.equal(find(p.root, (n) => n.tag === "table"), undefined);
  assert.doesNotMatch(p.text(), /Личные матчи/);
  assert.ok(button(p.root, "Показать подробно"));
  assert.deepEqual(p.byClass("draft-pick").map((n) => [n.textContent, n.attrs["aria-pressed"]]),
    [["Juggernaut+4,0 %", "true"], ["Spectre−3,0 %".replace("−", "-"), "false"]]);
  // второй герой: его матчапы, опасный враг помечен, выбор в адресе
  p.byClass("draft-pick")[1].events.click();
  assert.match(p.text(), /Бери Juggernaut/);
  assert.match(p.text(), /Spectre против каждого/);
  assert.match(p.text(), /Slark-5,0 %опасен/);
  assert.match(p.text(), /Haunt после пыли/);
  assert.equal(p.history.urls.at(-1), "#/draft?e=93,26&h=67");
  // обратно на лучшего — параметр героя уходит
  p.byClass("draft-pick")[0].events.click();
  assert.equal(p.history.urls.at(-1), "#/draft?e=93,26");
});

test("Драфт, подробно: победы и игры по матчапам, надёжность оценки у каждого героя", () => {
  const p = draftPage("e=93,26&h=67", false);
  assert.equal(button(p.root, "Показать подробно"), undefined);
  const table = find(p.root, (n) => n.tag === "table");
  assert.match(table.textContent, /Slarkопасен1 \/ 42 \/ 10-5,0 %/);
  assert.match(table.textContent, /Lion0 \/ 04 \/ 6\+2,0 %/);
  assert.match(p.text(), /Juggernautтолько профи\+4,0 %/);
  assert.match(p.text(), /Spectreмало своих игр-3,0 %/);
  assert.match(p.text(), /Что собрать/);
  assert.match(p.text(), /Невидимость: Slark/);
});

test("Драфт: враг добавляется по точному имени и по Enter, убирается крестиком, пять мест", () => {
  const p = draftPage("");
  assert.match(p.text(), /Добавь хотя бы одного героя врага/);
  assert.deepEqual(p.byClass("draft-slot").map((n) => n.textContent), ["Враг 1", "Враг 2", "Враг 3", "Враг 4", "Враг 5"]);
  const input = p.input();
  input.value = "sla";
  input.events.input();
  assert.match(p.text(), /Добавь хотя бы одного героя врага/);  // часть имени сама не добавляется
  let prevented = 0;
  input.events.keydown({ key: "Enter", preventDefault() { prevented += 1; } });
  assert.equal(prevented, 1);
  assert.equal(input.value, "");
  assert.equal(p.history.urls.at(-1), "#/draft?e=93");
  assert.match(p.text(), /Бери Juggernaut/);
  input.value = "Lion";
  input.events.input();
  assert.equal(p.history.urls.at(-1), "#/draft?e=93,26");
  assert.deepEqual(p.byClass("draft-slot").map((n) => find(n, (k) => k.className === "draft-slot-name").textContent),
    ["Slark", "Lion", "Враг 3", "Враг 4", "Враг 5"]);
  assert.equal(p.byClass("draft-remove").length, 2);
  // повтор и неизвестное имя — подсказка, а не молчание
  input.value = "Slark";
  input.events.change();
  assert.match(p.byClass("draft-hint")[0].textContent, /Slark уже среди врагов/);
  input.value = "ыыы";
  input.events.keydown({ key: "Enter", preventDefault() {} });
  assert.match(p.byClass("draft-hint")[0].textContent, /не нашёл/);
  assert.equal(p.history.urls.at(-1), "#/draft?e=93,26");
  // крестик убирает одного, «Очистить» — всех
  const remove = find(p.root, (n) => n.attrs?.["aria-label"] === "Убрать: Slark");
  remove.events.click();
  assert.equal(p.history.urls.at(-1), "#/draft?e=26");
  for (const name of ["Axe", "Timbersaw", "Skywrath Mage", "Oracle"]) {
    input.value = name;
    input.events.input();
  }
  assert.equal(input.disabled, true);
  assert.equal(input.placeholder, "Все пять врагов указаны");
  input.value = "Slark";
  input.events.input();
  assert.equal(p.history.urls.at(-1), "#/draft?e=26,2,98,101,111");
  click(p.root, "Очистить");
  assert.equal(p.history.urls.at(-1), "#/draft");
  assert.equal(input.disabled, false);
  assert.match(p.text(), /Добавь хотя бы одного героя врага/);
});

test("Драфт: герой из своего пула у врага выбывает из списка; занят весь пул — сообщение", () => {
  const p = draftPage("e=8,93&h=8");
  assert.match(p.text(), /Бери Spectre/);
  assert.deepEqual(p.byClass("draft-pick").map((n) => n.attrs["aria-pressed"]), ["true"]);
  assert.doesNotMatch(p.text(), /Нажми на героя/);
  assert.match(draftPage("e=8,67").text(), /Все герои из твоего пула уже заняты/);
});

test("Драфт: нет файла драфта — сообщение, а не падение", () => {
  const t = setup();
  t.S.draft = null;
  assert.match(t.viewDraft(new URLSearchParams("")).textContent, /Данных драфта пока нет/);
});

/* ---------- этап 2: кабинет — видимость, герои, данные ---------- */
const byText = (root, text) => find(root, (n) => n.tag === "button" && n.textContent === text);

test("Кабинет — видимость без поля в ответе: как у сервера по умолчанию, «Только я»", async () => {
  const user = { ...me, pool: [] };
  delete user.visibility;
  const root = (await server(user, {})).viewAccount();
  assert.equal(byText(root, "Только я").attrs["aria-pressed"], "true");
  assert.equal(byText(root, "Все").attrs["aria-pressed"], "false");
  assert.match(root.textContent, /видишь только ты/);
});

test("Кабинет — видимость: три варианта, PUT /api/me/settings, для «По ссылке» видна ссылка", async () => {
  const user = { ...me, visibility: "public", pool: [] };
  const t = await server(user, { "PUT /api/me/settings": { json: { ok: true,
    user: { ...user, visibility: "link", share: "/s/abcdefgh12345678/" } } } });
  const root = t.viewAccount();
  assert.match(root.textContent, /Кто видит мой профиль/);
  assert.equal(byText(root, "Все").attrs["aria-pressed"], "true");
  assert.match(root.textContent, /может открыть любой/);
  await click(root, "По ссылке");
  assert.deepEqual(t.calls.at(-1), { url: "/api/me/settings", method: "PUT", body: { visibility: "link" } });
  assert.equal(byText(root, "По ссылке").attrs["aria-pressed"], "true");
  assert.ok(links(root).some(([, u]) => u === "/s/abcdefgh12345678/"));
  const t2 = await server(user, { "PUT /api/me/settings": { status: 500 } });
  const root2 = t2.viewAccount();
  await click(root2, "Только я");
  assert.equal(byText(root2, "Все").attrs["aria-pressed"], "true");
  assert.match(root2.textContent, /Не получилось сохранить/);
});

test("Кабинет — герои: авто-пул, свой список из каталога с пределом, возврат к авто", async () => {
  const user = { ...me, pool: [{ hero_id: 67, role: 1, source: "auto" }], limits: { pool_size: 2 } };
  const saved = { ...user, pool: [{ hero_id: 8, role: null, source: "manual" }, { hero_id: 1, role: null, source: "manual" }] };
  const t = await server(user, {
    "GET /api/catalog": { json: { version: "v2", heroes: { 67: { name: "Spectre" }, 8: { name: "Juggernaut" }, 1: { name: "Anti-Mage" } } } },
    "PUT /api/me/heroes": { json: { ok: true, user: saved } } });
  const root = t.viewAccount();
  assert.match(root.textContent, /Подбираем сами.*Spectre/);
  await click(root, "Выбрать своих");
  const boxes = [...find(root, (n) => n.className === "hero-pick").walk()].filter((n) => n.type === "checkbox");
  assert.equal(boxes.length, 3);
  const label = (n) => n.parent.textContent.trim();
  assert.deepEqual(boxes.map(label), ["Anti-Mage", "Juggernaut", "Spectre"]);  // по алфавиту
  for (const b of boxes) { b.checked = true; b.events.change(); }
  assert.equal(boxes[2].checked, false);  // третий не влез в предел 2
  assert.match(root.textContent, /не больше 2 героев/);
  await click(root, "Сохранить");
  assert.deepEqual(t.calls.at(-1), { url: "/api/me/heroes", method: "PUT",
    body: { heroes: [{ hero_id: 1, pos: null }, { hero_id: 8, pos: null }] } });
  assert.match(root.textContent, /Свой список: Juggernaut, Anti-Mage/);
  await click(root, "Вернуть автоподбор");
  assert.deepEqual(t.calls.at(-1).body, { heroes: [] });
});

test("Кабинет — герои: каталога нет — понятное сообщение", async () => {
  const t = await server({ ...me, pool: [] }, { "GET /api/catalog": { json: { version: null, heroes: {} } } });
  const root = t.viewAccount();
  assert.match(root.textContent, /появятся после импорта/);
  await click(root, "Выбрать своих");
  assert.match(root.textContent, /Список героев сейчас недоступен/);
});

test("Кабинет — данные: выгрузка, готовый архив, удаление с подтверждением и отменой", async () => {
  const t = await server({ ...me, pool: [], export: { ready: 1700000000, until: 1700086400 } },
    { "POST /api/me/export": { json: { ok: true, export: { queued: true } } },
      "POST /api/me/delete": { json: { ok: true, purge: 1700604800 } } });
  const root = t.viewAccount();
  assert.ok(links(root).some(([text, u]) => u === "/api/me/export.zip" && /Архив готов/.test(text)));
  await click(root, "Скачать мои данные");
  assert.deepEqual(t.calls.at(-1), { url: "/api/me/export", method: "POST", body: null });
  assert.match(root.textContent, /Готовим архив/);
  await click(root, "Удалить аккаунт");
  assert.match(root.textContent, /сотрутся через 7 дней/);
  await click(root, "Отмена");
  assert.equal(byText(root, "Да, удалить"), undefined);
  assert.equal(t.calls.filter((c) => c.url === "/api/me/delete").length, 0);
  await click(root, "Удалить аккаунт");
  await click(root, "Да, удалить");
  assert.deepEqual(t.calls.at(-1), { url: "/api/me/delete", method: "POST", body: null });
  assert.match(root.textContent, /будут стёрты/);
  assert.ok(links(root).some(([, u]) => u === "/auth/steam"));
});

test("Кабинет — готовый архив остаётся ссылкой, пока готовится новый", async () => {
  const t = await server({ ...me, pool: [], export: { ready: 1700000000, until: 1700086400, queued: true } });
  const root = t.viewAccount();
  assert.ok(links(root).some(([, u]) => u === "/api/me/export.zip"));
  assert.match(root.textContent, /Новый архив готовится/);
});

test("Кабинет — выгрузка чаще трёх раз в час: своё сообщение", async () => {
  const t = await server({ ...me, pool: [] }, { "POST /api/me/export": { status: 429 } });
  const root = t.viewAccount();
  await click(root, "Скачать мои данные");
  assert.match(root.textContent, /не чаще трёх раз в час/);
});

test("Строки кабинета идут через t(ключ)", () => {
  const src = readFileSync(__dirname + "/../../docs/app.js", "utf8");
  for (const key of ["vis.title", "pool.title", "data.title", "del.ask", "pool.max"]) assert.ok(src.includes('t("' + key + '"'), key);
});

/* ---------- этап 3: обезличенная статистика ---------- */
function withNavigator(value, fn) {
  const old = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  Object.defineProperty(globalThis, "navigator", { value, configurable: true, writable: true });
  global.window = { scrollTo() {} };
  return Promise.resolve().then(fn).finally(() => {
    delete global.window;
    if (old) Object.defineProperty(globalThis, "navigator", old); else delete globalThis.navigator;
  });
}
const usageCalls = (t) => t.calls.filter((c) => c.url === "/api/usage").map((c) => c.body);

test("Статистика — visit раз в 30 минут на раздел, с режимом; только поля белого списка", async () => {
  await withNavigator({ doNotTrack: null }, async () => {
    const t = await server(me);
    t.location.hash = "#/hero/67";
    t.render();
    t.render();
    t.location.hash = "#/matches";  // раздела нет в белом списке
    t.render();
    t.location.hash = "";
    t.render();
    assert.deepEqual(usageCalls(t), [{ kind: "visit", section: "hero", mode: "detailed" },
      { kind: "visit", section: "home", mode: "detailed" }]);
    const realNow = Date.now;
    Date.now = () => realNow() + 31 * 60 * 1000;  // прошла 31 минута
    try {
      t.location.hash = "#/hero/67";
      t.render();
    } finally { Date.now = realNow; }
    assert.equal(usageCalls(t).length, 3);
  });
});

test("Статистика — без localStorage (приватный режим) visit помнится в памяти страницы", async () => {
  await withNavigator({ doNotTrack: null }, async () => {
    const t = await server(me);
    const set = t.stored.set.bind(t.stored);
    t.stored.set = (k, v) => { if (String(k).startsWith("dt_visit:")) throw new Error("QuotaExceededError"); return set(k, v); };
    const realNow = Date.now;
    let now = realNow();
    Date.now = () => now;
    try {
      t.location.hash = "#/hero/67";
      t.render();
      t.render();
      t.render();
      assert.equal(usageCalls(t).length, 1);
      now += 29 * 60 * 1000;
      t.render();
      assert.equal(usageCalls(t).length, 1);
      now += 2 * 60 * 1000;
      t.render();
      assert.equal(usageCalls(t).length, 2);
    } finally { Date.now = realNow; }
  });
});

test("Статистика — «Не отслеживать» и статический сайт: ни одного события", async () => {
  await withNavigator({ doNotTrack: "1" }, async () => {
    const t = await server(me);
    t.render();
    t.viewMatch("1");
    assert.deepEqual(usageCalls(t), []);
  });
  await withNavigator({ doNotTrack: null }, async () => {
    const t = setup();
    await t.loadMe();
    t.render();
    assert.deepEqual(usageCalls(t), []);
  });
});

test("Статистика — goal_shown один раз на свою цель; на чужой странице не шлётся", async () => {
  await withNavigator({ doNotTrack: null }, async () => {
    const t = await server(me);
    Object.assign(t.S.p.matches[0], { d: 9, flags: [{ id: "R-DEATHS", sev: "bad", text: "9 смертей" }] });
    t.viewMatch("1");
    t.viewMatch("1");
    t.viewHome();
    assert.deepEqual(usageCalls(t), [{ kind: "goal_shown", match_id: 1, rule_id: "R-DEATHS" }]);
    const other = await server(me);
    other.S.player = { account_id: 8 };
    Object.assign(other.S.p.matches[0], { d: 9, flags: [{ id: "R-DEATHS", sev: "bad", text: "9 смертей" }] });
    other.viewMatch("1");
    assert.deepEqual(usageCalls(other), []);
  });
});

/* ---------- страница матча: цель на чистой победе, гость, наблюдения, предметы, шапка ---------- */
const SPECTRE = JSON.parse(readFileSync(__dirname + "/../fixtures/match_9129679117.json", "utf8"));
function spectre(t) {
  t.S.p.matches = [structuredClone(SPECTRE.match)];
  t.S.p.heroes[67] = structuredClone(SPECTRE.hero);
  t.S.p.profile = structuredClone(SPECTRE.profile);
  Object.assign(t.S.c.items, { radiance: ["Radiance", "/apps/radiance.png"], manta: ["Manta Style", "/apps/manta.png"],
    magic_wand: ["Magic Wand", "/apps/wand.png"] });
  t.S.c.heroes[35] = ["Sniper"];
  return "9129679117";
}

test("Чистая победа 9129679117: цель «закрепи» по числам страницы героя, а не «сравни смерти»", async () => {
  const t = setup();
  t.stored.delete("dt_detail");
  const id = spectre(t);
  // крипы к 10-й: сейчас 57 при цели 57 — уже норма; крипы к 20-й: 142,2 при цели 152 — берётся она
  const goal = find(t.viewMatch(id), (n) => n.className === "match-next-goal");
  assert.match(goal.textContent, /Закрепи: 152\+ крипов к 20‑й минуте, как в этой игре\./);
  assert.doesNotMatch(goal.textContent, /сравни/);
  assert.equal(find(goal, (n) => n.className === "goal-pair num").textContent, "142твоя норма→152цель");
  assert.ok(find(goal, (n) => /goal-bar/.test(n.className || "")));
  // все крипы и предмет на цели — смерти по личной цели героя (как в ветке bad/warn), не по своему порогу
  const goals = t.S.p.heroes[67].goals;
  goals.find((g) => g.key === "lh20").value = 160;
  goals.find((g) => g.key === "lh30").value = 290;
  assert.match(t.viewMatch(id).textContent, /Закрепи: не больше 4 смертей за игру\..*5,2твоя норма→4цель/);
  // без целей героя — avg.last10 и уровень из флага
  delete t.S.p.heroes[67].goals;
  assert.match(t.viewMatch(id).textContent, /57\+ крипов к 10‑й минуте.*50твоя норма→57цель/);
  // без нормы вовсе — та же цель словами, без пары
  delete t.S.p.heroes[67].avg;
  const bare = t.viewMatch(id);
  assert.match(bare.textContent, /Закрепи: 57\+ крипов к 10‑й/);
  assert.equal(find(bare, (n) => n.className === "goal-pair num"), undefined);
  // хороших флагов нет — прежний запасной текст
  t.S.p.matches[0].flags = [];
  assert.match(t.viewMatch(id).textContent, /сравни число смертей с этой игрой \(1\)/);
  t.useLang("en");
  t.S.p.heroes[67] = structuredClone(SPECTRE.hero);
  t.S.p.matches = [structuredClone(SPECTRE.match)];
  assert.match(t.viewMatch(id).textContent, /Make it your usual: 152\+ last hits by minute 20.*142your usual→152goal/);
});

/* Пример разбора на главной (server/landing.py EXAMPLE, снимки tools/landing_shots.py) — матч, где тренер нашёл ошибку. */
const EXAMPLE = JSON.parse(readFileSync(__dirname + "/../fixtures/match_9117724250.json", "utf8"));
test("Пример главной 9117724250: в простом виде цель — смерти 8 → 4 с советом про станы, сверху находки, а не «закрепи»", () => {
  for (const lang of ["ru", "en"]) {
    const t = setup();
    t.stored.delete("dt_detail");
    if (lang === "en") t.useLang("en");
    t.S.p.matches = [structuredClone(EXAMPLE.match)];
    t.S.p.heroes[67] = structuredClone(EXAMPLE.hero);
    t.S.p.profile = structuredClone(EXAMPLE.profile);
    const page = t.viewMatch("9117724250");
    const goal = find(page, (n) => n.className === "match-next-goal");
    assert.match(goal.textContent, lang === "ru"
      ? /Перед входом в драку проверь, какие станы враг уже потратил\. Закончи следующую игру с числом смертей не больше 4\./
      : /Before you jump into a fight, check which stuns the enemy has already used\. Finish the next game with no more than 4 deaths\./);
    assert.equal(find(goal, (n) => n.className === "goal-pair num").textContent,
      lang === "ru" ? "8в этой игре→4цель" : "8this game→4goal");
    assert.doesNotMatch(page.textContent, /Закрепи|Make it your usual/);
    const items = [...find(page, (n) => n.className === "review-observations").walk()].filter((n) => n.tag === "li");
    assert.deepEqual(items.map((li) => li.childNodes[0].className), ["sev bad", "sev warn", "sev warn"]);
    assert.match(items[1].textContent, lang === "ru" ? /Крипы к 10-й: 42 \(медиана профи 50/ : /Last hits at 10 min: 42 \(pro median 50/);
  }
});

test("«Закрепи» — только на чистой катке: предупреждение, которого разбор не показывает, его отменяет", () => {
  const t = setup();
  const id = spectre(t);
  t.S.p.matches[0].flags.push({ id: "R-EVASION", sev: "warn", text: "У врага уклонение (Phantom Assassin), а MKB не было.", ev: {} });
  const text = t.viewMatch(id).textContent;
  assert.doesNotMatch(text, /Закрепи/);
  assert.match(text, /сравни число смертей с этой игрой \(1\)/);
  t.S.p.matches[0].flags.at(-1).id = "R-CSTOTAL";
  assert.doesNotMatch(t.viewMatch(id).textContent, /Закрепи/);
});

test("Цель «закрепи» не шлёт goal_shown: сервер (usage.goal_of) её пока не проверяет", async () => {
  await withNavigator({ doNotTrack: null }, async () => {
    const t = await server(me);
    const id = spectre(t);
    t.viewMatch(id);
    assert.deepEqual(usageCalls(t), []);
  });
});

test("Матч гостем: чей это матч в шапке и золотая кнопка входа под разбором; владельцу — ни того, ни другого", async () => {
  const guest = await server(null);
  const id = spectre(guest);
  guest.stored.delete("dt_detail");
  const page = guest.viewMatch(id);
  assert.match(find(page, (n) => n.className === "mhead-who").textContent, /Матч игрока.*AMAHASLA/);
  const cta = find(page, (n) => n.className === "match-cta");
  assert.match(cta.textContent, /Такую цель после каждой катки — по твоим матчам\..*Нужна открытая история матчей/);
  assert.deepEqual(links(cta), [["Войти через Steam", "/auth/steam"]]);
  assert.equal(find(cta, (n) => n.tag === "a").className, "btn");
  const owner = await server({ ...me, account_id: 7 });
  spectre(owner);
  const mine = owner.viewMatch(id);
  assert.equal(find(mine, (n) => n.className === "match-cta"), undefined);
  assert.equal(find(mine, (n) => n.className === "mhead-who"), undefined);
  const local = setup();
  spectre(local);
  assert.equal(find(local.viewMatch(id), (n) => n.className === "match-cta"), undefined);  // статический сайт: входа нет
});

test("Подробно: «Все наблюдения» без повторов разбора, оценка — точка и слово; итоговые предметы подписаны", () => {
  const t = setup();
  const id = spectre(t);
  const page = t.viewMatch(id);
  const all = find(page, (n) => n.className === "flag-list");
  assert.equal(all.childNodes.length, 3);  // 6 флагов минус 3, уже показанных в разборе
  assert.match(all.textContent, /^ХорошоВсего 1 смерть.*К сведениюЗолото: 25 %.*К сведениюЛидер врагов/);
  assert.doesNotMatch(all.textContent, /Крипы к 10-й/);
  const review = find(page, (n) => n.className === "review-observations");
  assert.deepEqual(review.childNodes.map((li) => li.childNodes[0].className), ["sev good", "sev good", "sev good"]);
  assert.equal(find(review, (n) => n.className === "sr").textContent, "Хорошо");
  assert.match(page.textContent, /Против Sniper, лидера врагов по нетворсу/);
  assert.match(page.textContent, /16\s648 \/ 9\s629нетворс: ты \/ он/);
  assert.doesNotMatch(find(page, (n) => n.className === "fact-groups").textContent, /16\.6k/);  // текст флага R-CARRY — из rules.py
  assert.doesNotMatch(page.textContent, /Флаги|Справка/);
  const named = find(page, (n) => n.className === "icons named");
  assert.match(named.textContent, /Manta Style.*Radiance/);
  const bought = find(page, (n) => n.tag === "figure" && n.attrs?.["data-name"] === "Magic Wand");
  assert.equal(bought.attrs.tabindex, "0");
  assert.match(bought.textContent, /5 мин/);
});

test("Шапка на телефоне: «Подробно» и «Меню» в одной строке, «Меню» раскрывает разделы", () => {
  const t = setup();
  t.setNav("match");
  const menu = button(t.byId.tools, "Меню");
  assert.ok(button(t.byId.tools, "Подробно"));
  assert.equal(menu.attrs["aria-expanded"], "false");
  menu.events.click();
  assert.equal(menu.attrs["aria-expanded"], "true");
  assert.ok(t.byId.top.classList.contains("open"));
  t.setNav("home");  // смена страницы закрывает меню
  assert.equal(t.byId.top.classList.contains("open"), false);
  // Escape закрывает и возвращает фокус на кнопку; клик вне шапки закрывает, клик внутри — нет
  const again = button(t.byId.tools, "Меню");
  again.events.click();
  t.document.handlers.keydown({ key: "Escape" });
  assert.equal(t.byId.top.classList.contains("open"), false);
  assert.equal(again.attrs["aria-expanded"], "false");
  assert.equal(again.focused, 1);
  again.events.click();
  t.byId.top.append(t.byId.nav);
  t.document.handlers.click({ target: t.byId.nav });
  assert.ok(t.byId.top.classList.contains("open"));
  t.document.handlers.click({ target: t.byId.app });
  assert.equal(t.byId.top.classList.contains("open"), false);
  assert.equal(again.focused, 1);
});

/* ---------- язык: русский и английский ---------- */
const CYR = /[А-Яа-яЁё]/;
const placeholders = (text) => (String(text).match(/\{\w+\}/g) || []).sort().join();

test("Язык — у en есть все ключи ru и наоборот, формы и подстановки совпадают", () => {
  const { RU, EN } = setup();
  assert.deepEqual(Object.keys(EN).sort(), Object.keys(RU).sort());
  for (const key of Object.keys(RU)) {
    assert.equal(Array.isArray(RU[key]), Array.isArray(EN[key]), key);
    if (Array.isArray(RU[key])) {
      assert.equal(RU[key].length, 3, key);  // по-русски три формы числительного
      assert.equal(EN[key].length, 2, key);
      assert.equal(placeholders(RU[key][0]), placeholders(EN[key][0]), key);
    } else assert.equal(placeholders(RU[key]), placeholders(EN[key]), key);
    assert.doesNotMatch([EN[key]].flat().join(" "), CYR, key + ": английский текст без русских букв");
  }
});

test("Язык — сторож: русских строк интерфейса мимо словаря в app.js нет", () => {
  const src = readFileSync(__dirname + "/../../docs/app.js", "utf8");
  const a = src.indexOf("/* i18n:ru:begin */"), b = src.indexOf("/* i18n:en:end */");
  assert.ok(a > 0 && b > a);
  const code = (src.slice(0, a) + src.slice(b)).replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, " "));
  const bad = code.split("\n").filter((line) => CYR.test(line.replace(/(^|\s)\/\/.*$/, "")) && !line.includes("i18n-data"));
  assert.deepEqual(bad, [], "русская строка мимо словаря RU: заведи ключ в RU и EN и бери его через t(\"ключ\")");
});

test("Язык — выбор: аккаунт, затем сохранённый выбор, затем язык браузера (ru/uk/be/kk — русский)", () => {
  const t = setup();
  const was = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  const browser = (language) => Object.defineProperty(globalThis, "navigator", { value: { language }, configurable: true });
  try {
    browser("en-US");
    assert.equal(t.pickLang(), "en");
    for (const lang of ["ru-RU", "uk-UA", "be", "kk-KZ"]) { browser(lang); assert.equal(t.pickLang(), "ru", lang); }
    browser("de-DE");
    assert.equal(t.pickLang(), "en");
    t.stored.set("dt_lang", "ru");
    assert.equal(t.pickLang(), "ru");
    t.stored.set("dt_lang", "xx");
    assert.equal(t.pickLang(), "en");
    t.S.me = { lang: "ru" };
    t.stored.set("dt_lang", "en");
    assert.equal(t.pickLang(), "ru", "у вошедшего язык аккаунта сильнее браузера");
  } finally { was ? Object.defineProperty(globalThis, "navigator", was) : delete globalThis.navigator; }
});

test("Язык — числительные: русские формы 1 / 2–4 / 5+ и 11–14, английские 1 / остальное", () => {
  const t = setup();
  t.useLang("ru");
  assert.deepEqual([1, 2, 5, 11, 21, 22, 25].map((n) => t.tn("n.games", n)),
    ["1 игра", "2 игры", "5 игр", "11 игр", "21 игра", "22 игры", "25 игр"]);
  t.useLang("en");
  assert.deepEqual([0, 1, 2, 5].map((n) => t.tn("n.games", n)), ["0 games", "1 game", "2 games", "5 games"]);
});

test("Язык — числа и даты: запятая и «%» с пробелом по-русски, точка и «%» вплотную по-английски", () => {
  const t = setup();
  t.useLang("ru");
  assert.equal(t.fmt(1.5), "1,5");
  assert.equal(t.pct(1, 2), "50 %");
  assert.match(t.dt(1700000000, true), /^\d\d\.\d\d\.\d{4}/);
  t.useLang("en");
  assert.equal(t.fmt(1.5), "1.5");
  assert.equal(t.pct(1, 2), "50%");
  assert.match(t.dt(1700000000, true), /Nov 2023/);
});

test("Язык — переключатель RU/EN: язык страницы, localStorage, cookie; у вошедшего — PUT настроек", async () => {
  const t = await server({ ...me, name: "Remi", lang: "ru", pool: [] }, { "PUT /api/me/settings": { json: { user: { lang: "en" } } } });
  global.window = { scrollTo() {}, addEventListener() {} };
  t.document.documentElement = { lang: "ru" };
  t.document.cookie = "";
  try {
    t.location.hash = "#/";
    t.setNav("home");
    const sw = find(t.byId.acct, (n) => n.className === "lang-switch");
    assert.deepEqual(sw.childNodes.map((b) => [b.textContent, b.attrs["aria-pressed"]]), [["RU", "true"], ["EN", "false"]]);
    t.setLang("en");
    await tick();
    assert.equal(t.getLang(), "en");
    assert.equal(t.document.documentElement.lang, "en");
    assert.equal(t.stored.get("dt_lang"), "en");
    assert.match(t.document.cookie, /^lang=en;/);
    // после перерисовки может уйти и событие статистики visit — смотрим последний запрос кабинета
    assert.deepEqual(t.calls.filter((c) => c.url !== "/api/usage").at(-1), { url: "/api/me/settings", method: "PUT", body: { lang: "en" } });
    assert.equal(t.S.me.lang, "en");
    assert.equal(button(t.byId.acct, "EN").attrs["aria-pressed"], "true");
  } finally { delete global.window; }
});

// Данные для английского: серверные тексты идут парой (text / text_en, label / label_en).
function englishData(t) {
  t.S.p.profile = { name: "Remi" };
  t.S.p.updated = 1700000000;
  t.S.p.overview = { games: 3, wins: 1, decided: 2, mmr: { est: 3000, anchor: 2900, target: 3100, medal: "Archon III", medal_floor: 2800,
    medal_ceil: 3000, w: 4, l: 3, wr30: 0.55, per_game: 25, games_needed: 8, note: "оценка ниже", note_en: "estimate was below", est_raw: 2950 } };
  t.S.p.heroes[67] = { games: 12, wins: 6, decided: 12, last10: [5, 10], avg: { last10: { gpm: 480 } },
    goals: [{ key: "lh10", label: "Крипы к 10-й минуте", label_en: "Last hits by minute 10", target: 48, target_note: "медиана профи",
      target_note_en: "pro median", norm: 60, norm_note: "лучшая четверть профи", norm_note_en: "pro top quarter", step_note: "ступень",
      step_note_en: "step 1 of 2", value: 40, n: 5, more: true, ok: false },
    { key: "d", label: "Смертей за игру", label_en: "Deaths per game", target: 4, target_note: "личная цель", target_note_en: "personal goal",
      value: 3, n: 1, more: false, ok: true }],
    series: [{ t: 1700000000, d: 5, gpm: 400, lh10: 40, lh20: 90, lh30: 150, core: 18, win: true }], items: [["radiance", 5, 3, 18]],
    matchups: [[8, 3, 1]] };
  t.S.c.cfg_heroes[67] = { core: "radiance" };
  Object.assign(t.S.p.matches[0], { t: 1700000000, k: 2, d: 9, a: 5, dur: 1800, gpm: 380, xpm: 500, lh: 175, dn: 5, lh5: [10, 21, 45, 101],
    ranked: true, parsed: true, items: [], buys: {}, flags: [{ id: "R-DEATHS", sev: "bad", text: "Девять смертей.", text_en: "9 deaths.", ev: {} },
      { id: "R-CS10", sev: "warn", text: "Крипы к 10-й: 21.", text_en: "Last hits at 10 min: 21.", ev: { pro_p50: 51 } }] });
}

test("Английский — страницы сайта без русских букв, а русские тексты данных заменены на text_en", async () => {
  const t = await server({ ...me, name: "Remi", lang: "en", pool: [], devices: [] });
  englishData(t);
  t.S.draft = structuredClone(DRAFT);
  t.S.draft.playbook_en = { "R-INVIS": { "*": ["Buy Dust before the first fight."], 67: ["Haunt after Dust."] } };
  t.useLang("en");
  global.window = { scrollTo() {}, addEventListener() {} };
  try {
    const pages = {
      home: t.viewHome(), hero: t.viewHero("67"), matches: t.viewMatches(new URLSearchParams()), match: t.viewMatch("1"),
      draft: t.viewDraft(new URLSearchParams("e=93,26")), account: t.viewAccount(), ab: t.viewAb(),
    };
    for (const [name, root] of Object.entries(pages)) assert.doesNotMatch(root.textContent, CYR, name + ": " + root.textContent.match(/.{0,30}[А-Яа-яЁё]+.{0,30}/)?.[0]);
    assert.match(pages.match.textContent, /Last hits at 10 min: 21\./);
    assert.match(pages.hero.textContent, /Last hits by minute 10/);
    assert.match(pages.draft.textContent, /Buy Dust before the first fight/);
    assert.match(pages.draft.textContent, /invisibility: Slark/);
    t.location.hash = "#/";
    t.render();
    assert.doesNotMatch(t.byId.nav.textContent + t.byId.tools.textContent + t.byId.acct.textContent, CYR);
    assert.equal(t.document.title, "DotaImprove — Remi — overview");
    t.footer();
    assert.doesNotMatch(t.byId.foot.textContent, CYR);
  } finally { delete global.window; }
});

test("Английский — старые данные без text_en показываются по-русски, а не пустыми", () => {
  const t = setup();
  t.useLang("en");
  Object.assign(t.S.p.matches[0], { d: 9, k: 1, a: 1, flags: [{ id: "R-CS10", sev: "warn", text: "Крипы к 10-й: 21.", ev: { pro_p50: 51 } }] });
  assert.match(t.viewMatch("1").textContent, /Крипы к 10-й: 21\./);
});

test("Английский — разбор своим ключом просит ответ по-английски и принимает английские слова", async () => {
  const good = JSON.stringify({ summaryRu: "You lost: 10 deaths.", goals: [{ ruleId: "R-DEATHS", actionRu: "Wait for their stuns.", whyRu: "You died 10 deaths." }],
    abstain: false });
  const t = setup([good]);
  t.useLang("en");
  const bad = t.checkReply(JSON.stringify({ summaryRu: "You lost with 7 deaths.", goals: [{ ruleId: "R-DEATHS", actionRu: "Wait.", whyRu: "Ok." }], abstain: false }), facts);
  assert.equal(bad.c.numbers, 0, "число смертей из английского текста сверяется с фактами");
  assert.equal(bad.c.result, 1);
  const wrong = t.checkReply(JSON.stringify({ summaryRu: "You won the game.", goals: [{ ruleId: "R-DEATHS", actionRu: "Wait.", whyRu: "Ok." }], abstain: false }), facts);
  assert.equal(wrong.c.result, 0, "исход «поражение» нельзя назвать победой по-английски");
});

/* ---------- позиции 1–5 (design/roles-contract.md) ---------- */
const SUPPORT_HERO = () => ({
  pos: 5, pos_source: "manual", support: true, games: 14, wins: 8, decided: 14, last10: [6, 10],
  goals: [
    { key: "d", label: "Смертей за игру", label_en: "Deaths per game", target: 4, target_note: "личная цель",
      target_note_en: "personal goal", norm: null, value: 2.4, more: false, ok: true },
    { key: "kp", label: "Участие в убийствах, %", label_en: "Kill participation, %", target: 61.5,
      target_note: "личная норма, 12 игр", target_note_en: "personal norm, 12 games", norm: null, value: 55.2, n: 5, more: true, ok: false },
    { key: "wards", label: "Вардов за игру", label_en: "Wards per game", target: 7.2, target_note: "личная норма, 6 игр",
      target_note_en: "personal norm, 6 games", norm: null, value: 9, n: 5, more: true, ok: true },
    // старый снимок мог прислать кор-цель — на 4–5 её не показываем
    { key: "lh10", label: "Крипы к 10-й минуте", target: 51, target_note: "медиана профи", norm: 60, value: 12, more: true, ok: false },
  ],
  series: [{ t: 1, d: 3, gpm: 300, kp: 60, wards: 8 }, { t: 2, d: 2, gpm: 280, kp: 50, wards: 10 }],
  avg: { last10: { gpm: 290, d: 2.5 } }, items: [], matchups: [],
});

test("Позиции — герой: позиция и её источник под именем; у поддержки цели kp/варды, без крипов и «профи»", () => {
  const t = setup();
  t.S.c.heroes[86] = ["Rubick"];
  t.S.p.heroes[86] = SUPPORT_HERO();
  t.S.bench = { heroes: { 86: { gpm: [520], lh: { 10: [51], 20: [120], 30: [160] }, timing: {} } } };
  const root = t.viewHero("86");
  const head = find(root, (n) => n.className === "hero-pos");
  assert.equal(head.textContent, "Позиция 5 · полная поддержка · выбрано вручную");
  const goals = [...root.walk()].filter((n) => /^goal( focus)?$/.test(n.className || ""));
  assert.deepEqual(goals.map((g) => g.childNodes[0].textContent), ["Смертей за игру", "Участие в убийствах, %", "Вардов за игру"]);
  assert.match(goals[1].textContent, /не меньше 61,5 \(личная норма, 12 игр\)/);
  assert.doesNotMatch(root.textContent, /профи|Крипы к|Phylactery|ключевой/);
  // смертей 2,4 при цели ≤ 4, варды 9 при цели 7,2 — цель выполнена, полоска полная (направление учтено)
  const bar = (g) => find(g, (n) => /goal-bar/.test(n.className || "")).childNodes[0].style.width;
  assert.equal(bar(goals[0]), "100%");
  assert.equal(bar(goals[2]), "100%");
  assert.equal(bar(goals[1]), "90%");
  // графики подробного вида: участие и варды вместо крипов и минуты предмета
  const charts = [...root.walk()].filter((n) => n.className === "panel chart-box").map((n) => n.textContent);
  assert.deepEqual(charts.map((c) => c.split("среднее")[0]), ["GPM", "Смерти за игру", "Участие в убийствах, %", "Варды за игру"]);
  assert.match(charts[2], /личная норма, 12 игр 61,5/);
  // кор-герой: позиция по своим играм, крипы на месте
  t.S.p.heroes[67] = { goals: [{ key: "lh10", label: "Крипы к 10-й минуте", target: 51, value: 40, more: true }],
    last10: [1, 1], series: [{ t: 0, d: 5 }], items: [], matchups: [], pos: 1, pos_source: "auto", pos_counts: { 1: 9 } };
  const core = t.viewHero("67");
  assert.equal(find(core, (n) => n.className === "hero-pos").textContent, "Позиция 1 · керри · чаще всего в твоих играх");
  assert.match(core.textContent, /Крипы к 10-й минуте/);
  // старые данные без позиции — строки нет; позиция из каталога (const.json) — с подписью «по каталогу героя»
  delete t.S.p.heroes[67].pos;
  assert.equal(find(t.viewHero("67"), (n) => n.className === "hero-pos"), undefined);
  t.S.c.cfg_heroes[67] = { pos: 1, pos_source: "catalog" };
  assert.match(find(t.viewHero("67"), (n) => n.className === "hero-pos").textContent, /по каталогу героя/);
  t.useLang("en");
  const en = t.viewHero("86");
  assert.equal(find(en, (n) => n.className === "hero-pos").textContent, "Position 5 · hard support · set manually");
  assert.match(en.textContent, /personal norm, 12 games/);
});

test("Позиции — «Сменить позицию» на своей странице героя шлёт пул {hero_id, pos}; на чужой кнопки нет", async () => {
  const user = { ...me, pool: [{ hero_id: 67, role: 1, pos: 1, source: "auto" }, { hero_id: 86, role: 2, pos: 2, source: "auto" }] };
  const t = await server(user, { "PUT /api/me/heroes": { json: { ok: true, user: { ...user,
    pool: [{ hero_id: 67, role: null, pos: null, source: "manual" }, { hero_id: 86, role: 4, pos: 4, source: "manual" }] } } } });
  t.S.c.heroes[86] = ["Rubick"];
  t.S.p.heroes[86] = SUPPORT_HERO();
  const root = t.viewHero("86");
  await click(root, "Сменить позицию");
  const sel = find(root, (n) => n.tag === "select");
  assert.equal(sel.value, "");  // авто-пул: роль из каталога — не выбор игрока, стоит «Авто»
  assert.deepEqual(sel.childNodes.map((o) => o.textContent), ["Авто", "Позиция 1 · керри", "Позиция 2 · мид",
    "Позиция 3 · сложная линия", "Позиция 4 · частичная поддержка", "Позиция 5 · полная поддержка"]);
  sel.value = "4";
  await click(root, "Сохранить позицию");
  assert.deepEqual(t.calls.at(-1), { url: "/api/me/heroes", method: "PUT",
    body: { heroes: [{ hero_id: 67, pos: null }, { hero_id: 86, pos: 4 }] } });
  assert.match(root.textContent, /Цели пересчитаются после следующего импорта/);
  // снова: теперь выбрано вручную 4 — оно и стоит в списке; «Авто» снимает выбор
  await click(root, "Сменить позицию");
  const sel2 = find(root, (n) => n.tag === "select");
  assert.equal(sel2.value, "4");
  sel2.value = "";
  await click(root, "Сохранить позицию");
  assert.deepEqual(t.calls.at(-1).body.heroes[1], { hero_id: 86, pos: null });
  // чужая страница и гость — без кнопки
  t.S.player = { account_id: 8 };
  assert.equal(button(t.viewHero("86"), "Сменить позицию"), undefined);
  const g = await server(null);
  g.S.p.heroes[86] = SUPPORT_HERO();
  assert.equal(button(g.viewHero("86"), "Сменить позицию"), undefined);
});

test("Позиции — «Мои герои»: у каждого героя выбор позиции, сохранение шлёт весь пул {hero_id, pos}", async () => {
  const user = { ...me, pool: [{ hero_id: 67, role: 1, pos: 1, source: "auto" }, { hero_id: 86, role: 2, pos: 2, source: "auto" }],
    limits: { pool_size: 3 } };
  const saved = { ...user, pool: [{ hero_id: 67, role: null, pos: null, source: "manual" }, { hero_id: 86, role: 5, pos: 5, source: "manual" }] };
  const t = await server(user, {
    "GET /api/catalog": { json: { version: "v2", heroes: { 67: { name: "Spectre" }, 86: { name: "Rubick" }, 1: { name: "Anti-Mage" } } } },
    "PUT /api/me/heroes": { json: { ok: true, user: saved } } });
  t.S.c.heroes[86] = ["Rubick"];
  const root = t.viewAccount();
  const selects = () => [...find(root, (n) => n.className === "pool-pos").walk()].filter((n) => n.tag === "select");
  assert.deepEqual(selects().map((s) => [s.attrs["aria-label"], s.value]), [["Позиция: Spectre", ""], ["Позиция: Rubick", ""]]);
  const rubick = selects()[1];
  rubick.value = "5";
  await rubick.events.change();
  assert.deepEqual(t.calls.at(-1), { url: "/api/me/heroes", method: "PUT",
    body: { heroes: [{ hero_id: 67, pos: null }, { hero_id: 86, pos: 5 }] } });
  assert.match(root.textContent, /Свой список: Spectre, Rubick/);
  assert.match(root.textContent, /Цели пересчитаются после следующего импорта/);
  assert.equal(selects()[1].value, "5");
  // «Выбрать своих»: у оставшегося героя выбранная позиция сохраняется, новый — «Авто»
  await click(root, "Выбрать своих");
  const boxes = [...find(root, (n) => n.className === "hero-pick").walk()].filter((n) => n.type === "checkbox");
  const am = boxes.find((b) => b.parent.textContent.trim() === "Anti-Mage");
  am.checked = true; am.events.change();
  await click(root, "Сохранить");
  assert.deepEqual(t.calls.at(-1).body, { heroes: [{ hero_id: 67, pos: null }, { hero_id: 86, pos: 5 }, { hero_id: 1, pos: null }] });
});

test("Позиции — матч поддержки: позиция в шапке, цель на следующую игру по R-KP / R-WARDS / R-STACKS", () => {
  const t = setup();
  t.stored.delete("dt_detail");
  t.S.c.heroes[86] = ["Rubick"];
  t.S.p.heroes[86] = SUPPORT_HERO();
  const m = { id: 5, hero: 86, win: false, parsed: false, pos: 5, k: 2, d: 3, a: 6, kp: 32, gpm: 280, dur: 2400,
    flags: [{ id: "R-KP", sev: "warn", text: "Участие в убийствах 32 % при твоей норме 61 %.", ev: { kp: 32, baseline: 61.5 } }] };
  t.S.p.matches = [m];
  const root = t.viewMatch("5");
  assert.equal(find(root, (n) => n.className === "badge pos").textContent, "позиция 5");
  const goal = () => find(t.viewMatch("5"), (n) => n.className === "match-next-goal");
  assert.match(goal().textContent, /цель — 62 % участия в убийствах/);
  assert.equal(find(goal(), (n) => n.className === "goal-pair num").textContent, "32в этой игре→62цель");
  // без личной нормы — общий порог 50
  delete m.flags[0].ev.baseline;
  assert.match(goal().textContent, /цель — 50 % участия/);
  m.flags = [{ id: "R-WARDS", sev: "warn", text: "Ни одного варда.", ev: { wards: 0, obs: 0, sen: 0 } }];
  assert.match(goal().textContent, /Поставь хотя бы 4 варда за игру\..*0в этой игре→4цель/);
  m.flags[0].ev.baseline = 6.2;
  assert.match(goal().textContent, /хотя бы 7 вардов/);
  m.flags = [{ id: "R-STACKS", sev: "warn", text: "Ни одного стака.", ev: { stacks: 0 } }];
  assert.match(goal().textContent, /Застакай хотя бы 3 лагеря за игру/);
  // старый матч без позиции — бейджа нет
  delete m.pos;
  assert.equal(find(t.viewMatch("5"), (n) => n.className === "badge pos"), undefined);
  t.useLang("en");
  m.flags = [{ id: "R-KP", sev: "warn", text: "x", text_en: "Kill participation 32%.", ev: { kp: 32, baseline: 61.5 } }];
  assert.match(goal().textContent, /aim for 62% kill participation/);
});

test("Позиции — «Закрепи» на 4–5 берёт цели поддержки героя, а не крипы и предметы", () => {
  const t = setup();
  t.stored.delete("dt_detail");
  t.S.c.heroes[86] = ["Rubick"];
  t.S.p.heroes[86] = SUPPORT_HERO();
  t.S.c.items.phylactery = ["Phylactery"];
  const m = { id: 6, hero: 86, win: true, parsed: true, pos: 5, k: 5, d: 1, a: 20, kp: 70, lh5: [5, 10, 15, 20, 25, 30],
    buys: { phylactery: 14 }, flags: [
      { id: "R-CS10", sev: "good", text: "Крипы к 10-й.", ev: { pro_p75: 60 } },
      { id: "R-CORE", sev: "good", text: "Phylactery вовремя.", ev: { item: "phylactery", pro_median: 15 } },
      { id: "R-KP", sev: "good", text: "Участие 70 %.", ev: { kp: 70, baseline: 61.5 } },
    ] };
  t.S.p.matches = [m];
  const goal = find(t.viewMatch("6"), (n) => n.className === "match-next-goal");
  assert.match(goal.textContent, /Закрепи: 62 %\+ участия в убийствах/);
  assert.equal(find(goal, (n) => n.className === "goal-pair num").textContent, "55,2твоя норма→62цель");
  assert.doesNotMatch(goal.textContent, /крипов|Phylactery/);
  // цели участия у героя нет — кор-метрики всё равно не берутся, остаются смерти по личной цели
  t.S.p.heroes[86].goals = t.S.p.heroes[86].goals.filter((g) => g.key !== "kp");
  m.flags.push({ id: "R-DEATHS", sev: "good", text: "Одна смерть." });
  t.S.p.heroes[86].goals[0].value = 5;
  assert.match(t.viewMatch("6").textContent, /Закрепи: не больше 4 смертей/);
});

test("Позиции — обзор: «Твои позиции» из overview.pos_counts, самые частые, редкие не в счёт", () => {
  const t = setup();
  t.S.p.overview.pos_counts = { 5: 6, 1: 9, 3: 1 };
  assert.equal(find(t.viewHome(), (n) => /home-pos/.test(n.className || "")).textContent, "Твои позиции: 1 · 5");
  t.stored.delete("dt_detail");
  assert.match(t.viewHome().textContent, /Твои позиции: 1 · 5/);
  delete t.S.p.overview.pos_counts;
  assert.equal(find(t.viewHome(), (n) => /home-pos/.test(n.className || "")), undefined);
  t.useLang("en");
  t.S.p.overview.pos_counts = { 2: 4 };
  assert.match(t.viewHome().textContent, /Your positions: 2/);
  t.S.p.overview.pos_counts = { 1: 9, 5: 2, null: 6 };  // игры без позиции — в знаменателе: 2 из 17 < 15 %
  assert.match(t.viewHome().textContent, /Your positions: 1(?! ·)/);
});

test("Форматтеры Intl кэшируются, но вывод тот же, что у toLocaleString, и язык берётся актуальный", () => {
  const t = setup();
  // эталон — прежний код: новый форматтер на каждый вызов
  const time = { hour: "2-digit", minute: "2-digit" };
  const options = (lang, long) => lang === "ru"
    ? (long ? { day: "2-digit", month: "2-digit", year: "numeric", ...time } : { day: "2-digit", month: "2-digit", ...time })
    : (long ? { day: "numeric", month: "short", year: "numeric", ...time } : { day: "numeric", month: "short", ...time });
  const short = (lang) => lang === "ru" ? { day: "2-digit", month: "2-digit" } : { day: "numeric", month: "short" };
  const locale = { ru: "ru-RU", en: "en-GB" };
  const stamps = [1700000000, 1796801326, 1735689599, 1704067200, 1751328000];
  // ru → en → ru: после смены языка кэш не отдаёт форматтер прежнего
  for (const lang of ["ru", "en", "ru", "en"]) {
    t.useLang(lang);
    for (const ts of stamps) {
      assert.equal(t.dt(ts, true), new Date(ts * 1000).toLocaleString(locale[lang], options(lang, true)), lang + " long " + ts);
      assert.equal(t.dt(ts), new Date(ts * 1000).toLocaleString(locale[lang], options(lang, false)), lang + " short " + ts);
      assert.equal(t.dshort(ts), new Date(ts * 1000).toLocaleDateString(locale[lang], short(lang)), lang + " day " + ts);
      assert.equal(t.gfmt(ts), new Intl.NumberFormat(locale[lang], { maximumFractionDigits: 0 }).format(ts), lang + " num");
    }
  }
  t.useLang("ru");
  assert.notEqual(t.dt(stamps[1], true), (t.useLang("en"), t.dt(stamps[1], true)));
  // граничные значения: как у toLocaleString — пусто, «Invalid Date» вместо исключения
  t.useLang("ru");
  assert.equal(t.dt(null), "—");
  assert.equal(t.dt(undefined, true), "—");
  assert.equal(t.dt(NaN), "Invalid Date");
  assert.equal(t.dshort(undefined), "Invalid Date");
  assert.equal(t.dshort("x"), "Invalid Date");
  // множественное число следует за языком: 21 игра / 21 games, 2 игры / 2 games
  t.useLang("ru");
  assert.equal(t.tn("n.games", 21), t.RU["n.games"][0].replace("{n}", 21));
  assert.equal(t.tn("n.games", 2), t.RU["n.games"][1].replace("{n}", 2));
  assert.equal(t.tn("n.games", 5), t.RU["n.games"][2].replace("{n}", 5));
  t.useLang("en");
  assert.equal(t.tn("n.games", 1), t.EN["n.games"][0].replace("{n}", 1));
  assert.equal(t.tn("n.games", 2), t.EN["n.games"][1].replace("{n}", 2));
});

test("Шрифты в CSS просят адрес с ?v= (сервер отдаёт его на год), у страницы есть значок", () => {
  const { existsSync } = require("node:fs");
  const css = readFileSync(__dirname + "/../../docs/style.css", "utf8");
  const urls = [...css.matchAll(/url\(([^)]+)\)/g)].map((m) => m[1]);
  assert.ok(urls.length >= 2, "шрифты Inter на месте");
  for (const url of urls) {
    assert.match(url, /^fonts\/[\w-]+\.woff2\?v=\d+$/, url);
    assert.ok(existsSync(__dirname + "/../../docs/" + url.split("?")[0]), url);
  }
  const html = readFileSync(__dirname + "/../../docs/index.html", "utf8");
  const icon = html.match(/<link rel="icon" href="([^"]+)"/);
  assert.ok(icon && existsSync(__dirname + "/../../docs/" + icon[1]), "<link rel=icon> ведёт на существующий файл");
});

// ---- Запуск init(): порядок запросов и исходы (локальный режим, гость, вошедший, отказы) ----
// gated: запросы повисают, пока тест их не завершит (видно, что стартовало одновременно); иначе отвечает таблица routes.
function boot({ search = "", routes = null } = {}) {
  const asked = [], gates = new Map();
  const main = new Element("main"), byId = { app: main };
  const stored = new Map();
  const document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag), title: "",
    documentElement: {}, addEventListener() {}, getElementById: (id) => (byId[id] ??= new Element(id)) };
  const location = { hash: "", search, pathname: "/", assign() {} };
  const window = { scrollTo() {}, addEventListener() {} };
  const reply = (status, json) => ({ ok: status < 400, status, json: async () => json });
  const fetch = (url) => {
    asked.push(url);
    if (routes) {
      const r = routes[url] ?? [404];
      return r === "error" ? Promise.reject(new Error("network")) : Promise.resolve(reply(r[0], r[1]));
    }
    return new Promise((resolve, reject) => gates.set(url, { resolve, reject }));
  };
  const load = new Function("document", "localStorage", "fetch", "location", "history", "window",
    app + "\nreturn { S, init };");
  const ui = load(document, { getItem: (k) => stored.get(k), setItem: (k, v) => stored.set(k, v), removeItem: (k) => stored.delete(k) },
    fetch, location, { replaceState() {} }, window);
  const answer = (url, status, json) => gates.get(url).resolve(reply(status, json));
  const tick = () => new Promise((r) => setTimeout(r, 0));
  return { ...ui, asked, answer, tick, root: main };
}
const pFile = { matches: [{ id: 1, t: 100, hero: 67, win: true, flags: [] }], heroes: {}, overview: { mmr: {} } };
const cFile = { heroes: { 67: ["Spectre"] }, items: {}, cfg_heroes: { 67: {} } };
const D = (name) => "data/" + name;
const SHARED = ["const.json", "bench.json", "ai.json", "votes.json", "draft.json", "ai_inputs.json"];
const okRoutes = (extra = {}) => ({ "/api/me": [404], [D("index.json")]: [200, { players: [{ account_id: 7, name: "X" }] }],
  [D("const.json")]: [200, cFile], [D("p7.json")]: [200, pFile], ...extra });
const runInit = async (opts) => { const b = boot(opts); await b.init(); return b; };
const failed = (b) => /обнови страницу/.test(b.root.textContent);

test("init: файлы без привязки к игроку стартуют вместе с /api/me и index.json, p<id>.json — сразу после index.json", async () => {
  const b = boot();
  const started = b.init();
  await b.tick();
  assert.deepEqual(b.asked.slice().sort(), ["/api/me", D("index.json"), ...SHARED.map(D)].sort());
  assert.ok(!b.asked.includes(D("p7.json")), "p7.json ждёт index.json");
  b.answer("/api/me", 404);
  b.answer(D("index.json"), 200, { updated: 5, players: [{ account_id: 7, name: "X" }, { account_id: 8, name: "Y" }] });
  await b.tick(); await b.tick();
  assert.ok(b.asked.includes(D("p7.json")));
  for (const name of SHARED) b.answer(D(name), name === "const.json" ? 200 : 404, name === "const.json" ? cFile : undefined);
  b.answer(D("p7.json"), 200, pFile);
  await started;
  assert.equal(b.S.p, pFile);
  assert.equal(b.S.c, cFile);
  assert.match(b.root.textContent, /Spectre/);
});

test("init: локальный режим, гость и вошедший сервера — S.server / S.me разные, данные те же", async () => {
  const cases = [[[404], false, null], [[200, { user: null }], true, null],
    [[200, { user: { account_id: 7, name: "Я", lang: "en" } }], true, "Я"]];
  for (const [me, server, user] of cases) {
    const b = await runInit({ routes: okRoutes({ "/api/me": me, "/api/votes": [200, { votes: {}, totals: {} }] }) });
    assert.equal(b.S.server, server, JSON.stringify(me));
    assert.equal(b.S.me?.name ?? null, user);
    assert.equal(b.S.p, pFile);
    assert.equal(b.S.c, cFile);
    assert.ok(!failed(b));
    assert.equal(b.asked.includes("/api/votes"), !!user);
  }
});

test("init: ?player= выбирает игрока из списка, берётся его p<id>.json", async () => {
  const players = [{ account_id: 7, name: "X" }, { account_id: 8, name: "Y" }];
  const b = await runInit({ search: "?player=8", routes: okRoutes({ [D("index.json")]: [200, { players }], [D("p8.json")]: [200, pFile] }) });
  assert.equal(b.S.player.account_id, 8);
  assert.ok(b.asked.includes(D("p8.json")) && !b.asked.includes(D("p7.json")));
  const first = await runInit({ search: "?player=999", routes: okRoutes({ [D("index.json")]: [200, { players }] }) });
  assert.equal(first.S.player.account_id, 7);  // неизвестный игрок — первый из списка
});

test("init: отказ index.json, p<id>.json или const.json — «обнови страницу», годных данных нет", async () => {
  const bad = {
    "index.json 404": { [D("index.json")]: [404] },
    "index.json оборвался": { [D("index.json")]: "error" },
    "index.json без игроков": { [D("index.json")]: [200, { players: [] }] },
    "index.json с чужим форматом": { [D("index.json")]: [200, { players: [{ account_id: "x" }] }] },
    "p<id>.json 404": { [D("p7.json")]: [404] },
    "p<id>.json оборвался": { [D("p7.json")]: "error" },
    "p<id>.json без матчей": { [D("p7.json")]: [200, { heroes: {}, overview: { mmr: {} } }] },
    "const.json 404": { [D("const.json")]: [404] },
    "const.json без героев": { [D("const.json")]: [200, { items: {} }] },
    "всё оборвалось": { [D("index.json")]: "error", [D("const.json")]: "error", [D("p7.json")]: "error" },
  };
  for (const [name, extra] of Object.entries(bad)) {
    const b = await runInit({ routes: okRoutes(extra) });
    assert.ok(failed(b), name);
    assert.ok(!Array.isArray(b.S.c?.heroes) && !(b.S.p?.matches?.length && b.S.c?.heroes && !failed(b)), name);
  }
});

test("init: необязательные файлы (bench, ai, votes, draft, ai_inputs) не нужны, битые отбрасываются", async () => {
  const b = await runInit({ routes: okRoutes({
    [D("bench.json")]: [200, { heroes: { 67: {} }, source: "s" }], [D("ai.json")]: [200, { matches: {} }],
    [D("votes.json")]: [200, { votes: [] }],                     // не словарь — отбрасывается
    [D("draft.json")]: "error",                                  // сеть — null, не отказ страницы
    [D("ai_inputs.json")]: [200, { matches: {}, arms: {} }],     // нет prompts — отбрасывается
  }) });
  assert.ok(!failed(b));
  assert.deepEqual(b.S.bench, { heroes: { 67: {} }, source: "s" });
  assert.deepEqual(b.S.ai, { matches: {} });
  assert.equal(b.S.votes, null);
  assert.equal(b.S.draft, null);
  assert.equal(b.S.aiIn, null);
  const bare = await runInit({ routes: okRoutes() });          // ни одного необязательного
  assert.ok(!failed(bare));
  assert.deepEqual([bare.S.bench, bare.S.ai, bare.S.votes, bare.S.draft, bare.S.aiIn], [null, null, null, null, null]);
});

test("Словарь: каждый ключ ru/en где-то используется (буквально или по динамическому префиксу)", () => {
  const src = readFileSync(__dirname + "/../../docs/app.js", "utf8");
  const begin = src.indexOf("/* i18n:ru:begin */"), end = src.indexOf("/* i18n:en:end */");
  const code = src.slice(0, begin) + src.slice(end);
  // динамические ключи: t("chart." + k), t(`pos.${x}`), EN["why." + cat]
  const prefixes = [...code.matchAll(/(?:\bt[n]?\(|\b(?:EN|RU)\[)\s*(?:"([\w.]+)"\s*\+|`([\w.]+)\$\{)/g)].map((m) => m[1] || m[2]);
  const unused = Object.keys(RU_KEYS()).filter((key) => !code.includes('"' + key + '"') && !prefixes.some((p) => key.startsWith(p)));
  assert.deepEqual(unused, [], "ключ словаря нигде не вызывается: удали из RU и EN вместе");
});
function RU_KEYS() { return setup().RU; }

/* ---------- открытая бета: условия, согласие, очередь, импорт, «Начало», сборка героя ---------- */
const me7 = (extra = {}) => ({ account_id: 7, name: "Реми", lang: "ru", steam_id: "1", devices: [], pool: [],
  limits: { pool_size: 8 }, ...extra });
function beta(extra = {}, api = {}, responses = []) {
  globalThis.window = { scrollTo() {}, addEventListener() {} };
  const t = setup(responses, api);
  t.byId.app = new Element("main");
  t.S.server = true;
  t.S.me = me7(extra);
  t.S.c.items.radiance = ["Radiance"];
  t.S.c.items.echo_sabre = ["Echo Sabre"];
  t.S.c.items.manta = ["Manta Style"];
  return t;
}
const hrefs = (root) => [...root.walk()].filter((n) => n.tag === "a").map((n) => [n.textContent, n.href]);
const answer = (json, status = 200) => ({ status, json });

test("Условия и конфиденциальность: ru и en, версия, GitHub для связи, переход между документами", () => {
  const t = beta();
  for (const [kind, title, must] of [["terms", "Условия использования", /Алекс \(Лёша\)[^]*не связаны с Valve[^]*товарный знак Valve[^]*OpenDota/],
    ["privacy", "Конфиденциальность", /Рекламы, сторонней аналитики[^]*через 7 дней[^]*90 дней[^]*закрыта: её видишь только ты/]]) {
    const root = t.viewLegal(kind);
    assert.equal(root.childNodes[0].textContent, title);
    assert.match(root.textContent, /Версия 2026-12-10/);
    assert.match(root.textContent, must);
    assert.ok(hrefs(root).some(([, href]) => href === "https://github.com/Alexeyhehey/dota-tracker/issues"), kind);
    assert.deepEqual(hrefs(root).filter(([, href]) => href.startsWith("#/")).map(([, href]) => href), ["#/terms", "#/privacy"]);
  }
  t.useLang("en");
  assert.match(t.viewLegal("terms").textContent, /Terms of use[^]*not affiliated with Valve[^]*trademark of Valve Corporation/);
  assert.match(t.viewLegal("privacy").textContent, /Who can see your profile[^]*is private: only you/);
});

test("Политика (версия 2026-12-10): события по аккаунту, заметки админа, гости без cookie для счёта, срок 48 ч и 90 дней — ru и en", () => {
  const t = beta();
  assert.equal(t.TERMS_VERSION, "2026-12-10");
  const ru = t.viewLegal("privacy").textContent;
  assert.match(ru, /События по твоему аккаунту[^]*Видит их только администратор[^]*Заметки администратора[^]*Гости сайта[^]*cookie для счёта визитов не ставятся[^]*через 48 часов[^]*Global Privacy Control/);
  assert.match(ru, /Чего мы не собираем[^]*IP-адреса[^]*Рекламы, сторонней аналитики/);
  assert.match(ru, /включая события и заметки администратора[^]*События по аккаунту хранятся 90 дней/);
  assert.doesNotMatch(ru, /Обезличенные события|Сырые события/);
  // сервер ставит гостю cookie lang (?lang= и переключатель), join (/join/<код>) и login_* (вход через Steam):
  // политика их называет и не обещает «гостям cookie не ставятся»
  assert.match(ru, /Гости сайта[^]*переключил язык[^]*ссылку-приглашение[^]*вход через Steam/);
  assert.match(ru, /Cookie только рабочие: вход, выбранный язык[^]*код приглашения/);
  assert.doesNotMatch(ru, /не ставим cookie|гостям при визите они не ставятся/);
  // выключатель в клиенте не останавливает отметку связи клиента
  assert.match(ru, /В клиенте можно выключить отправку событий[^]*Когда клиент выходил на связь, записывается всегда/);
  assert.doesNotMatch(ru, /в клиенте их можно выключить/);
  t.useLang("en");
  const en = t.viewLegal("privacy").textContent;
  assert.match(en, /Events on your account[^]*Only the administrator[^]*Administrator's notes[^]*Site visitors[^]*no cookies are set to count visits[^]*48 hours[^]*Global Privacy Control/);
  assert.match(en, /including events and the administrator's notes[^]*Account events are kept for 90 days/);
  assert.match(en, /Site visitors[^]*switching the language[^]*invite link[^]*Steam sign-in/);
  assert.match(en, /Cookies are functional only: sign-in, the chosen language[^]*invite code/);
  assert.doesNotMatch(en, /we set no cookies|visitors who aren't signed in get none/);
  assert.match(en, /In the client you can turn off sending events[^]*When the client was last online is always recorded/);
  assert.doesNotMatch(en, /in the client you can turn them off/);
});

test("Страницы /terms, /privacy и #/terms: маршрут по адресу, а хэш главнее", () => {
  const t = beta();
  t.location.pathname = "/terms";
  assert.deepEqual(t.routeParts().seg, ["terms", ""]);
  t.location.hash = "#/privacy";
  assert.deepEqual(t.routeParts().seg, ["privacy"]);
  t.location.pathname = "/join/ab12-cd";
  t.location.hash = "";
  assert.deepEqual(t.routeParts().seg, ["join", "ab12-cd"]);
  t.location.pathname = "/u/7/";
  assert.deepEqual(t.routeParts().seg, []);
});

test("Согласие: без него вместо страницы условия и «Принимаю»; принял — POST с версией и обычная страница", async () => {
  const t = beta({ consent: null }, { "POST /api/me/consent": answer({ ok: true }), "POST /api/sync": answer({}) });
  t.render();
  const page = t.byId.app.textContent;
  assert.match(page, /Прежде чем начать/);
  assert.match(page, /не связаны с Valve/);
  assert.deepEqual(hrefs(t.byId.app).filter(([, href]) => href.startsWith("#/")).map(([, href]) => href), ["#/terms", "#/privacy"]);
  assert.ok(button(t.byId.app, "Выйти"), "отказаться — выйти");
  await click(t.byId.app, "Принимаю");
  assert.deepEqual(t.calls.find((c) => c.url === "/api/me/consent").body, { version: "2026-12-10" });
  assert.equal(t.S.me.consent, "2026-12-10");
  assert.ok(t.calls.some((c) => c.url === "/api/sync"), "первый сбор матчей ждал согласия");
  assert.doesNotMatch(t.byId.app.textContent, /Прежде чем начать/);
  assert.match(t.byId.app.textContent, /Spectre|Обзор|Последняя/i);
});

test("Согласие: ошибка сохранения не пускает дальше; принятая версия, старый сервер и чужая страница — без экрана", async () => {
  const t = beta({ consent: null }, { "POST /api/me/consent": answer({}, 500) });
  t.render();
  await click(t.byId.app, "Принимаю");
  assert.match(t.byId.app.textContent, /Не получилось сохранить согласие/);
  assert.equal(t.S.me.consent, null);
  assert.equal(button(t.byId.app, "Принимаю").disabled, false);
  for (const extra of [{ consent: "2026-12-10" }, {}]) {   // принято; поля нет вовсе (старый сервер)
    const ok = beta(extra);
    ok.render();
    assert.doesNotMatch(ok.byId.app.textContent, /Прежде чем начать/);
  }
  const other = beta({ consent: null, account_id: 99 });     // зашёл на чужой профиль — не его согласие
  other.render();
  assert.doesNotMatch(other.byId.app.textContent, /Прежде чем начать/);
  other.location.hash = "#/terms";
  const own = beta({ consent: null });                       // сами документы закрывать согласием нельзя
  own.location.hash = "#/terms";
  own.render();
  assert.match(own.byId.app.textContent, /Условия использования/);
});

test("Лист ожидания: «ты в очереди №N», проверка снова — место появилось, и страница открывается", async () => {
  const t = beta({ consent: "2026-12-10", beta: { seat: false, queue: 7 } },
    { "GET /api/me": [answer({ user: me7({ consent: "2026-12-10", beta: { seat: false, queue: 5 } }) }),
      answer({ user: me7({ consent: "2026-12-10", beta: { seat: true, queue: null } }) })] });
  t.render();
  assert.match(t.byId.app.textContent, /Бета по приглашениям/);
  assert.match(t.byId.app.textContent, /Ты в очереди: № 7\./);
  assert.match(t.byId.app.textContent, /ссылка-приглашение/);
  // что будет дальше и что клиент можно ставить уже сейчас (без места он честно ждёт: match_end → reason "seat")
  assert.match(t.byId.app.textContent, /сайт сам начнёт собирать твои матчи[^]*ничего делать не нужно/);
  assert.match(t.byId.app.textContent, /Клиент можно поставить уже сейчас[^]*разбор матчей начнётся, когда место появится/);
  assert.ok(hrefs(t.byId.app).some(([text, href]) => text === "Скачать установщик" && href.endsWith("/DotaImprove-Setup.cmd")));
  assert.match(t.byId.app.textContent, /Браузер и Windows могут предупредить/);
  const gold = [...t.byId.app.walk()].filter((n) => /(^| )main( |$)/.test(n.className || ""));
  assert.equal(gold.length, 1, "золото — только «Проверить снова»");
  await click(t.byId.app, "Проверить снова");
  assert.match(t.byId.app.textContent, /№ 5/);                // очередь продвинулась
  await click(t.byId.app, "Проверить снова");
  assert.doesNotMatch(t.byId.app.textContent, /Бета по приглашениям/);
  assert.equal(t.S.me.beta.seat, true);
  t.useLang("en");
  const en = beta({ beta: { seat: false, queue: null } });
  en.useLang("en");
  en.render();
  assert.match(en.byId.app.textContent, /Invitation-only beta[^]*waiting list/);
  assert.match(en.byId.app.textContent, /You can install the client now/);
});

test("Лист ожидания: место есть (seat: true) и поле beta не пришло — обычная страница", () => {
  for (const extra of [{ beta: { seat: true, queue: null } }, {}]) {
    const t = beta(extra);
    t.render();
    assert.doesNotMatch(t.byId.app.textContent, /Бета по приглашениям/);
  }
});

test("Приглашение /join/<код>: гостю — вход через Steam с языком, вошедшему — переход к своему сайту", () => {
  const guest = beta();
  guest.S.me = null;
  assert.deepEqual(hrefs(guest.viewJoin()), [["Войти через Steam", "/auth/steam?lang=ru"]]);
  assert.match(guest.viewJoin().textContent, /место в бете за тобой/);
  assert.deepEqual(hrefs(beta().viewJoin()), [["Открыть DotaImprove", "/u/7/"]]);
  guest.useLang("en");
  assert.deepEqual(hrefs(guest.viewJoin()), [["Sign in with Steam", "/auth/steam?lang=en"]]);
});

test("Нет матчей: ищем, потом «Expose Public Match Data» с шагами; «Проверить снова» запускает сбор и ждёт его", async () => {
  const status = [answer({ synced: true, queued: false }), answer({ synced: true, queued: true }), answer({ synced: true, queued: false })];
  const t = beta({}, { "GET /api/u/7/status": status, "POST /api/sync": answer({ ok: true }),
    "GET /u/7/data/p7.json": answer({ matches: [] }) });
  t.S.p.matches = [];
  t.byId.app.append(t.viewImport());
  const root = t.byId.app;
  await tick();
  assert.match(root.textContent, /Включи «Expose Public Match Data»/);
  assert.match(root.textContent, /шестерёнки[^]*вкладку Social[^]*Options[^]*Expose Public Match Data[^]*Проверить снова/);
  // установщик виден и без матчей: иначе новичку негде скачать клиент
  assert.ok(hrefs(root).some(([text, href]) => text === "Скачать установщик" && /DotaImprove-Setup\.cmd$/.test(href)));
  assert.match(root.textContent, /Перед первой игрой/);
  await click(root, "Проверить снова");
  await tick(); await tick();
  assert.deepEqual(t.calls.filter((c) => c.method === "POST").map((c) => c.url), ["/api/sync"]);
  assert.match(root.textContent, /Матчей пока нет/);           // сбор кончился, а матчей у OpenDota нет
  assert.equal(t.location.reloads, 0);
  assert.match(root.textContent, /Включи «Expose Public Match Data»/);
});

test("Нет матчей: идёт сбор — страница ждёт и обновляется, когда матчи появились; ошибка и 429 понятны", async () => {
  const t = beta({}, { "GET /api/u/7/status": [answer({ synced: true, queued: true }), answer({ synced: true, queued: true }),
    answer({ synced: true, queued: false })], "GET /u/7/data/p7.json": answer({ matches: [{ id: 1 }] }) });
  t.S.p.matches = [];
  t.byId.app.append(t.viewImport());
  await tick();
  assert.match(t.byId.app.textContent, /Ищем твои матчи/);
  for (let i = 0; i < 6; i++) await tick();
  assert.deepEqual(t.delays, [8, 8]);
  assert.equal(t.location.reloads, 1);
  const err = beta({}, { "GET /api/u/7/status": answer({ synced: false, queued: false, error: "x", error_code: "source", retry: true }),
    "POST /api/sync": answer({}, 429) });
  err.byId.app.append(err.viewImport());
  await tick();
  assert.match(err.byId.app.textContent, /Не получилось получить матчи[^]*OpenDota/);
  await click(err.byId.app, "Попробовать снова");
  assert.match(err.byId.app.textContent, /не чаще раза в минуту/);
  const first = beta({}, { "GET /api/u/7/status": answer({ synced: false, queued: false }) });
  first.byId.app.append(first.viewImport());
  await tick();
  assert.ok(button(first.byId.app, "Собрать матчи"));
});

test("Нет матчей в своём профиле: вместо обзора, матчей, героя и матча — поиск; кабинет открыт", async () => {
  const t = beta({}, { "GET /api/u/7/status": answer({ synced: true, queued: false }) });
  t.S.p.matches = [];
  for (const hash of ["#/", "#/matches", "#/hero/67", "#/match/1"]) {
    t.location.hash = hash;
    t.render();
    await tick();
    assert.match(t.byId.app.textContent, /Expose Public Match Data/, hash);
  }
  t.location.hash = "#/account";
  t.render();
  assert.match(t.byId.app.textContent, /Профиль/);
  assert.doesNotMatch(t.byId.app.textContent, /шестерёнки/);
});

test("«Начало»: четыре шага, незакрытые ведут к действию; закрываются по привязке, GSI и игре после неё", () => {
  const fresh = beta();
  let panel = fresh.startPanel();
  assert.match(panel.textContent, /Осталось шагов: 3 из 4/);
  assert.match(panel.textContent, /Скачать установщик/);
  assert.match(panel.textContent, /нет цифровой подписи[^]*Подробнее[^]*Выполнить в любом случае/);
  // запуск .cmd без подписи: синее окно SmartScreen или «Предупреждение системы безопасности» (чистая Windows 11)
  assert.match(panel.textContent, /Windows защитила ваш компьютер[^]*Предупреждение системы безопасности» — «Запустить»/);
  // предупреждение браузера при скачивании .cmd
  assert.match(panel.textContent, /Браузер и Windows[^]*В браузере подтверди, что сохраняешь файл/);
  assert.ok(find(panel, (n) => n.tag === "code" && n.textContent === "-gamestateintegration"));
  assert.ok(hrefs(panel).some(([text, href]) => text === "Скачать установщик" && href.endsWith("/DotaImprove-Setup.cmd")));
  assert.ok(hrefs(panel).some(([, href]) => href === "/link"));
  const main = [...panel.walk()].filter((n) => /\bmain\b/.test(n.className || ""));
  assert.equal(main.length, 1, "золотая кнопка одна — у ближайшего шага");
  const linked = beta({ devices: [{ id: 1, name: "ПК", created: 100 }] });
  linked.S.p.matches[0].t = 50;                                 // матч был до привязки клиента — не считается
  panel = linked.startPanel();
  assert.match(panel.textContent, /Осталось шагов: 2 из 4/);
  linked.S.p.matches[0].t = 150;                                // игра после привязки: нет поля GSI — шаг Dota считается сделанным
  assert.equal(linked.startPanel(), null, "все четыре шага — панель исчезает");
  const known = beta({ devices: [{ id: 1, name: "ПК", created: 100 }], gsi_ok: null });
  known.S.p.matches[0].t = 150;                                 // сервер говорит, что данных игры ещё не было
  assert.match(known.startPanel().textContent, /Осталось шагов: 1 из 4/);
  known.S.me.gsi_ok = 1234;
  assert.equal(known.startPanel(), null);
  const guest = beta();
  guest.S.me = null;
  assert.equal(guest.startPanel(), null);
  delete fresh.S.me.devices;                                    // старый сервер без списка устройств
  assert.equal(fresh.startPanel(), null);
});

test("«Начало» стоит на обзоре и в кабинете, пока не закрыто, и не мешает чужому профилю", () => {
  const t = beta();
  t.location.hash = "#/";
  t.render();
  assert.match(t.byId.app.textContent, /НачалоОсталось шагов|Начало.*Осталось шагов/);
  assert.equal([...t.byId.app.walk()].filter((n) => /(^| )main( |$)/.test(n.className || "")).length, 0, "на обзоре золото — только у цели");
  t.location.hash = "#/account";
  t.render();
  assert.match(t.byId.app.textContent, /Осталось шагов/);
  assert.equal([...t.byId.app.walk()].filter((n) => /(^| )main( |$)/.test(n.className || "")).length, 1, "в кабинете — одна главная кнопка");
  const other = beta({ account_id: 99 });
  other.render();
  assert.doesNotMatch(other.byId.app.textContent, /Осталось шагов/);
});

test("Сборка героя: «Твоя сборка» из снимка и от игрока, пометка про мало игр профи, чужому — без кнопки", () => {
  const t = beta({ pool: [{ hero_id: 67, role: 1, pos: 1, source: "manual", build: null, build_auto: "radiance" }] });
  t.S.p.heroes[67] = { build: { core: "radiance", source: "auto", n: 6, catalog: false } };
  let box = t.heroBuild(67);
  assert.match(box.textContent, /Твоя сборка: Radiance/);
  assert.match(box.textContent, /по твоим последним играм: 6 из 20/);
  assert.match(box.textContent, /Мало игр профи с этой сборкой/);
  assert.ok(button(box, "Сменить сборку"));
  t.S.p.heroes[67].build = { core: "echo_sabre", source: "default", catalog: true };
  assert.match(t.heroBuild(67).textContent, /Твоя сборка: Echo Sabre[^]*вариант по умолчанию/);
  assert.doesNotMatch(t.heroBuild(67).textContent, /Мало игр профи/);
  t.S.me.pool[0].build = "manta";                               // выбрала сама — это главнее снимка
  assert.match(t.heroBuild(67).textContent, /Твоя сборка: Manta Style · выбрана тобой/);
  t.S.me.account_id = 99;                                       // чужой профиль: сборка из снимка, правки нет
  t.S.p.heroes[67].build = { core: "radiance", source: "auto", n: 6, catalog: true };
  box = t.heroBuild(67);
  assert.match(box.textContent, /Radiance/);
  assert.equal(button(box, "Сменить сборку"), undefined);
  delete t.S.p.heroes[67].build;                                // нет сборки в снимке — нет и строки
  assert.equal(t.heroBuild(67), null);
});

test("Сборка героя: «Сменить сборку» читает пакет героя, сохраняет PUT с build, позиция и пул не теряют сборку", async () => {
  const pack = { roles: { 1: { builds: [{ core: "echo_sabre", default: true, n: 300, share: 0.4 }, { core: "radiance", n: 98, share: 0.13 }] } },
    main_role: 1 };
  const saved = me7({ pool: [{ hero_id: 67, role: 1, pos: 1, source: "manual", build: "radiance", build_auto: "echo_sabre" },
    { hero_id: 8, role: 2, pos: 2, source: "manual", build: "manta" }] });
  const t = beta({ pool: [{ hero_id: 67, role: 1, pos: 1, source: "manual", build: null, build_auto: "echo_sabre" },
    { hero_id: 8, role: 2, pos: 2, source: "manual", build: "manta" }] },
  { "GET /api/catalog": answer({ version: "v2", heroes: { 67: { name: "Spectre", patches: ["7.40"] } } }),
    "GET /catalog/v2/heroes/67.json": answer(pack), "PUT /api/me/heroes": answer({ user: saved }) });
  t.S.p.heroes[67] = { build: { core: "echo_sabre", source: "auto", n: 8, catalog: true } };
  const box = t.heroBuild(67);
  await click(box, "Сменить сборку");
  const sel = find(box, (n) => n.tag === "select");
  assert.deepEqual(sel.childNodes.map((o) => o.textContent), ["Авто: Echo Sabre", "Echo Sabre · 40 % игр профи", "Radiance · 13 % игр профи"]);
  assert.equal(sel.value, "");
  sel.value = "radiance";
  await click(box, "Сохранить сборку");
  assert.deepEqual(t.calls.find((c) => c.method === "PUT").body,
    { heroes: [{ hero_id: 67, pos: 1, build: "radiance" }, { hero_id: 8, pos: 2, build: "manta" }] });
  assert.match(box.textContent, /Сборка сохранена/);
  assert.match(box.textContent, /Radiance/);
  assert.deepEqual(t.poolWithPos(8, 3), [{ hero_id: 67, pos: 1, build: "radiance" }, { hero_id: 8, pos: 3, build: "manta" }]);
});

test("Сборка героя: автовыбор в PUT — без ключа build; нет пакета — понятное сообщение; пул полон — отказ", async () => {
  const t = beta({ pool: [{ hero_id: 67, role: 1, pos: 1, source: "manual", build: "radiance" }] },
    { "GET /api/catalog": answer({ version: "v1", heroes: {} }), "GET /catalog/v1/heroes/67.json": answer({}, 404),
      "PUT /api/me/heroes": answer({ user: me7({ pool: [{ hero_id: 67, role: 1, pos: 1, source: "manual", build: null }] }) }) });
  t.S.p.heroes[67] = {};
  const box = t.heroBuild(67);
  await click(box, "Сменить сборку");
  const sel = find(box, (n) => n.tag === "select");
  assert.deepEqual(sel.childNodes.map((o) => o.textContent), ["Авто (по твоим играм)", "Radiance"]);   // выбранной вне каталога сборке место есть
  sel.value = "";
  await click(box, "Сохранить сборку");
  assert.deepEqual(t.calls.find((c) => c.method === "PUT").body, { heroes: [{ hero_id: 67, pos: 1 }] });
  const none = beta({}, { "GET /api/catalog": answer({ version: "v1", heroes: {} }), "GET /catalog/v1/heroes/67.json": answer({}, 404) });
  const b2 = none.heroBuild(67);
  await click(b2, "Сменить сборку");
  assert.match(b2.textContent, /Вариантов сборки для этого героя пока нет/);
  const full = beta({ limits: { pool_size: 1 }, pool: [{ hero_id: 8, role: 1, source: "manual" }] });
  const b3 = full.heroBuild(67);
  await click(b3, "Сменить сборку");
  assert.match(b3.textContent, /уже 1 героев/);
});

test("Страница героя: «Ориентиры профи: патч …» из каталога и «Твоя сборка» стоят до целей; на 4–5 их нет", async () => {
  const t = beta({}, { "GET /api/catalog": answer({ version: "v2", heroes: { 67: { patches: ["7.40", "7.39e"] }, 8: {} } }) });
  t.S.p.heroes[67] = { games: 5, wins: 3, decided: 5, last10: [3, 5], goals: [], series: [], items: [], matchups: [],
    build: { core: "radiance", source: "auto", n: 5, catalog: true } };
  const root = t.viewHero("67");
  await tick();
  assert.match(root.textContent, /Твоя сборка: Radiance/);
  assert.match(root.textContent, /Ориентиры профи: патчи 7\.40, 7\.39e/);
  t.S.p.heroes[8] = { games: 5, wins: 3, decided: 5, last10: [3, 5], goals: [], series: [], items: [], matchups: [] };
  await tick();
  assert.doesNotMatch(t.viewHero("8").textContent, /Ориентиры профи/);
  t.S.p.heroes[8].support = true;
  assert.doesNotMatch(t.viewHero("8").textContent, /сборк/i);
});

test("Кабинет: у героев пула строка сборки с «Сменить сборку»; выбранная вручную видна", () => {
  const t = beta({ pool: [{ hero_id: 67, role: 1, pos: 1, source: "manual", build: "radiance", build_auto: "echo_sabre" }] });
  t.S.p.heroes[67] = { build: { core: "echo_sabre", source: "auto", n: 7, catalog: true } };
  t.S.p.overview.mmr = {};
  const root = t.viewAccount();
  assert.match(root.textContent, /Сборка: Radiance · выбрана тобой/);
  assert.ok(button(root, "Сменить сборку"));
});

test("Шапка и подвал страниц без данных: вход, язык, документы; логотип ведёт на главную", () => {
  const t = beta();
  const top = new Element("header"), brand = new Element("a");
  top.querySelector = () => brand;
  t.byId.top = top;
  t.S.light = true;
  t.setNavLight();
  assert.equal(brand.href, "/");
  assert.deepEqual(hrefs(t.byId.acct), [["Реми", "/u/7/#/account"]]);
  assert.ok(button(t.byId.tools, "Меню"));
  t.footer();
  assert.deepEqual(hrefs(t.foot), [["Условия использования", "#/terms"], ["Конфиденциальность", "#/privacy"]]);
  t.S.me = null;
  t.setNavLight();
  assert.deepEqual(hrefs(t.byId.acct), [["Войти через Steam", "/auth/steam?lang=ru"]]);
});

test("Подвал полного сайта на сервере: ссылки на условия и конфиденциальность; без сервера — нет", () => {
  const t = beta();
  t.S.idx = { updated: 1 };
  t.footer();
  assert.deepEqual(hrefs(t.foot).slice(0, 2), [["Условия использования", "#/terms"], ["Конфиденциальность", "#/privacy"]]);
  t.S.server = false;
  t.footer();
  assert.deepEqual(hrefs(t.foot), []);
});

test("init: /terms и /privacy грузят только /api/me — без данных игрока; приглашение и условия гостю открыты", async () => {
  for (const [pathname, text] of [["/terms", /Условия использования/], ["/privacy", /Что мы храним/], ["/join/ab12", /Тебя пригласили/]]) {
    const load = new Function("document", "localStorage", "fetch", "location", "history", "window", app + "\nreturn { S, init };");
    const asked = [], main = new Element("main"), byId = { app: main };
    const document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag), title: "",
      documentElement: {}, addEventListener() {}, getElementById: (id) => (byId[id] ??= new Element(id)) };
    const location = { hash: "", search: "", pathname, assign() {} };
    const fetch = async (url) => { asked.push(url); return { ok: url === "/api/me", status: url === "/api/me" ? 200 : 404, json: async () => ({ user: null }) }; };
    const ui = load(document, { getItem: () => null, setItem() {}, removeItem() {} }, fetch, location, { replaceState() {} },
      { scrollTo() {}, addEventListener() {} });
    await ui.init();
    assert.deepEqual(asked, ["/api/me"], pathname);
    assert.match(main.textContent, text, pathname);
    assert.equal(ui.S.light, true);
  }
});

test("init: свой /u/<id>/ без снимка матчей — каркас без данных (согласие, очередь, поиск), чужой — «обнови страницу»", async () => {
  const run = async (pathname, me) => {
    const main = new Element("main"), byId = { app: main };
    const document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag), title: "",
      documentElement: {}, addEventListener() {}, getElementById: (id) => (byId[id] ??= new Element(id)) };
    const location = { hash: "", search: "", pathname, assign() {} };
    const fetch = async (url) => url === "/api/me" ? { ok: true, status: 200, json: async () => ({ user: me }) }
      : url === "/api/u/7/status" ? { ok: true, status: 200, json: async () => ({ synced: true, queued: false }) }
        : { ok: false, status: 404, json: async () => ({}) };
    const load = new Function("document", "localStorage", "fetch", "location", "history", "window", app + "\nreturn { S, init };");
    const ui = load(document, { getItem: () => null, setItem() {}, removeItem() {} }, fetch, location, { replaceState() {} },
      { scrollTo() {}, addEventListener() {} });
    await ui.init();
    await tick();
    return { text: main.textContent, ui };
  };
  const mine = { account_id: 7, name: "Реми", lang: "ru", consent: "2026-12-10", beta: { seat: true } };
  assert.match((await run("/u/7/", mine)).text, /Expose Public Match Data/);
  assert.match((await run("/u/7/", { ...mine, consent: null })).text, /Прежде чем начать/);
  assert.match((await run("/u/7/", { ...mine, beta: { seat: false, queue: 3 } })).text, /№ 3/);
  assert.match((await run("/u/8/", mine)).text, /обнови страницу/);          // не его профиль
});

test("Импорт: на каждый error_code сервера (source, failed, budget и всё, что есть в server/texts.py) есть текст ru/en", () => {
  const t = setup();
  const server = readFileSync(__dirname + "/../../server/texts.py", "utf8");
  const codes = new Set(["source", "failed", "budget",
    ...[...server.matchAll(/"err\.(\w+)"/g)].map((m) => m[1]).filter((c) => c !== "retry")]);
  for (const lang of ["ru", "en"]) {
    t.useLang(lang);
    for (const code of codes) {
      const key = "imp.err." + code;
      assert.ok((lang === "ru" ? t.RU : t.EN)[key], lang + ": нет " + key);
      assert.equal(t.t(key) === key, false, key);
    }
  }
  t.useLang("ru");
  assert.match(t.t("imp.err.budget"), /обновим завтра/);
});

test("Особый режим игры (m.gm): метка в списке и на странице матча, вместо разбора — строка про режим, цели нет", () => {
  const t = setup();
  const SKIP = /Особый режим — в цели и разбор не входит/;
  t.S.p.matches = [{ id: 1, t: 200, hero: 67, win: true, ranked: true, parsed: true, k: 5, d: 1, a: 3, gpm: 500, flags: [] },
    { id: 2, t: 100, hero: 67, win: false, gm: 23, k: 9, d: 4, a: 2, gpm: 800, flags: [] },
    { id: 3, t: 50, hero: 8, win: true, gm: 99, flags: [] }];
  const rows = [...t.viewMatches(new URLSearchParams()).walk()].filter((n) => n.tag === "tr");
  assert.match(rows[1].textContent, /Spectre/);
  assert.doesNotMatch(rows[1].textContent, /Turbo|Особый режим/);               // обычный матч — как раньше
  assert.match(rows[2].textContent, /Turbo/);
  assert.match(rows[3].textContent, /Особый режим/);                           // неизвестный код — общее название
  const badge = find(rows[2], (n) => /\bbadge\b/.test(n.className || ""));
  assert.doesNotMatch(badge.className, /\brk\b/);                              // спокойная метка, не «рейтинг» и не золото
  for (const detail of [true, false]) {
    if (!detail) t.stored.delete("dt_detail");
    const page = t.viewMatch("2");
    assert.match(page.textContent, /Turbo/);
    assert.match(page.textContent, SKIP);
    assert.doesNotMatch(page.textContent, /Цель на следующую игру|Закрепи|GPM 800|Смертей за матч/);
    assert.doesNotMatch(t.viewMatch("1").textContent, SKIP);
  }
  const only = [...t.viewMatches(new URLSearchParams("r=1")).walk()].filter((n) => n.tag === "tr");
  assert.equal(only.length, 2, "фильтр «Только рейтинг» по-прежнему отбирает рейтинговые матчи");
  assert.match(t.viewHome().textContent, /Spectre/);
  t.S.p.matches.reverse();
  assert.match(t.viewHome().textContent, SKIP);                                // последний матч — особый режим
  t.useLang("en");
  assert.match(t.viewMatch("2").textContent, /Special game mode — not part of goals and review/);
  assert.match(t.viewMatch("3").textContent, /Special mode/);
});

// ---- Пустой кабинет новичка (10.12): статус сбора с сервера, «Перед первой игрой», выход и настройки без матчей ----
const SOURCE_DOWN = { synced: null, queued: true, error: "x", error_code: "source", retry: true };

test("Нет матчей: сбор в очереди после сбоя — причина с сервера и «Проверить сейчас», а не вечное «ищем»", async () => {
  const t = beta({}, { "GET /api/u/7/status": [answer(SOURCE_DOWN), answer(SOURCE_DOWN), answer({ synced: 5, queued: false })],
    "GET /u/7/data/p7.json": answer({ matches: [{ id: 1 }] }) });
  t.setSleep(() => new Promise(() => {}));             // сам опрос не наступает: видно, что будит кнопка
  t.S.p.matches = [];
  t.byId.app.append(t.viewImport());
  await tick();
  const root = t.byId.app;
  assert.match(root.textContent, /Ищем твои матчи[^]*Источник данных OpenDota сейчас не отвечает\. Повторим сами\./);
  assert.doesNotMatch(root.textContent, /Обычно это занимает до минуты/);
  const status = find(root, (n) => n.tag === "p" && /не отвечает/.test(n.textContent));
  assert.equal(status.attrs?.role, "status");
  click(root, "Проверить сейчас");
  await tick(); await tick();
  assert.equal(t.calls.filter((c) => c.url === "/api/u/7/status").length, 2);
  assert.match(root.textContent, /Пока без изменений/);
  click(root, "Проверить сейчас");
  for (let i = 0; i < 4; i++) await tick();
  assert.equal(t.location.reloads, 1);                 // сбор закончился, матчи есть — страница обновилась
  t.useLang("en");
  const en = beta({}, { "GET /api/u/7/status": answer(SOURCE_DOWN) });
  en.useLang("en");
  en.setSleep(() => new Promise(() => {}));
  en.byId.app.append(en.viewImport());
  await tick();
  assert.match(en.byId.app.textContent, /OpenDota data source isn't responding right now\. We'll retry on our own\.[^]*Check now/);
});

test("Нет матчей: опрос кончился — «дольше обычного» и золотая «Проверить сейчас»; статус не пришёл — тоже кнопка", async () => {
  const t = beta({}, { "GET /api/u/7/status": answer({ synced: null, queued: true }) });
  t.S.p.matches = [];
  t.byId.app.append(t.viewImport());
  for (let i = 0; i < 80; i++) await tick();
  assert.equal(t.delays.length, 29);
  const root = t.byId.app;
  assert.match(root.textContent, /дольше обычного/);
  assert.doesNotMatch(root.textContent, /страница обновится сама/);
  assert.match(button(root, "Проверить сейчас").className, /(^| )main( |$)/);
  click(root, "Проверить сейчас");
  await tick(); await tick();
  assert.ok(t.calls.filter((c) => c.url === "/api/u/7/status").length > 30, "кнопка запускает опрос заново");
  const off = beta({}, { "GET /api/u/7/status": [answer({}, 500), answer({ synced: null, queued: true })] });
  off.setSleep(() => new Promise(() => {}));
  off.byId.app.append(off.viewImport());
  await tick();
  assert.match(off.byId.app.textContent, /Не получилось узнать состояние импорта[^]*Проверить сейчас/);
  click(off.byId.app, "Проверить сейчас");
  await tick(); await tick();
  assert.match(off.byId.app.textContent, /Забираем матчи из OpenDota/);
});

test("Нет матчей: 429 на /api/sync — сообщение и свежий статус с сервера", async () => {
  const t = beta({}, { "GET /api/u/7/status": [answer({ synced: null, queued: false, error: "x", error_code: "failed" }), answer(SOURCE_DOWN)],
    "POST /api/sync": answer({}, 429) });
  t.setSleep(() => new Promise(() => {}));
  t.byId.app.append(t.viewImport());
  await tick();
  await click(t.byId.app, "Попробовать снова");
  await tick(); await tick();
  assert.equal(t.calls.filter((c) => c.url === "/api/u/7/status").length, 2);
  assert.match(t.byId.app.textContent, /OpenDota сейчас не отвечает[^]*не чаще раза в минуту/);
});

test("Нет матчей: «Перед первой игрой» — история матчей, окно без рамки, клиент; слова те же, что на главной (ru/en)", () => {
  const t = beta({}, { "GET /api/u/7/status": answer({ synced: null, queued: true }) });
  t.setSleep(() => new Promise(() => {}));
  const texts = readFileSync(__dirname + "/../../server/texts.py", "utf8");
  const landing = (key) => [...texts.matchAll(new RegExp('"landing\\.' + key + '": "([^"]*)"', "g"))].map((m) => m[1]);
  for (const [lang, i] of [["ru", 0], ["en", 1]]) {
    t.useLang(lang);
    assert.equal(t.t("prep.s1"), landing("step1")[i], lang);
    assert.equal(t.t("prep.s2"), landing("borderless")[i], lang);
    const root = t.viewImport();
    const prep = find(root, (n) => /gate-prep/.test(n.className || ""));
    assert.ok(prep, lang);
    assert.match(prep.textContent, lang === "ru" ? /Перед первой игрой[^]*Social → Options[^]*Borderless Window[^]*Скачать установщик/
      : /Before your first game[^]*Social → Options[^]*Borderless Window[^]*Download the installer/);
    assert.ok(hrefs(prep).some(([, href]) => /DotaImprove-Setup\.cmd$/.test(href)));
    assert.ok(hrefs(prep).some(([, href]) => href === "/link"));
    assert.equal(find(prep, (n) => /(^| )main( |$)/.test(n.className || "")), undefined, "золото — только у главной кнопки экрана");
  }
});

// Новичок видел два разных списка: без матчей — без параметра запуска, в кабинете — без Expose Public Match Data.
test("Настройка Dota — один список в «Перед первой игрой» и в шаге «Настроить Dota»: история матчей, окно без рамки, параметр запуска (ru/en)", () => {
  const t = beta({}, { "GET /api/u/7/status": answer({ synced: null, queued: true }) });
  t.setSleep(() => new Promise(() => {}));
  // путь к параметрам запуска — тот же, что называет клиент, когда параметра нет (tracker/i18n.py)
  const i18n = readFileSync(__dirname + "/../../tracker/i18n.py", "utf8");
  const flagPath = [...i18n.matchAll(/"win\.chk\.flag\.bad": "[^":]*: ([^"]*)"/g)].map((m) => m[1]);
  assert.equal(flagPath.length, 2);
  const steps = (root) => [...root.walk()].filter((n) => /(^| )setup-step( |$)/.test(n.className || "")).map((n) => n.textContent);
  for (const [lang, i] of [["ru", 0], ["en", 1]]) {
    t.useLang(lang);
    const prep = steps(find(t.viewImport(), (n) => /gate-prep/.test(n.className || "")));
    const start = steps(t.startPanel());
    assert.equal(prep.length, 3, lang);
    assert.deepEqual(start, prep, lang + ": в кабинете тот же список");
    assert.match(prep[0], /Expose Public Match Data/, lang);
    assert.match(prep[1], /Borderless Window/, lang);
    assert.match(prep[2], /-gamestateintegration/, lang);
    assert.ok(prep[2].includes(flagPath[i]), lang + ": путь как в клиенте — " + flagPath[i]);
  }
});

test("Нет матчей: кабинет и «Выйти» видны на экране поиска; кабинет без снимка — видимость, данные, выход", async () => {
  const t = beta({ visibility: "public" }, { "GET /api/u/7/status": answer({ synced: null, queued: true }), "POST /api/logout": answer({ ok: true }) });
  t.setSleep(() => new Promise(() => {}));
  t.S.light = true;
  t.S.player = null;
  t.S.p = undefined;
  t.S.c = undefined;
  t.render();
  await tick();
  const app = t.byId.app;
  assert.match(app.textContent, /Ищем твои матчи/);
  assert.ok(hrefs(app).some(([text, href]) => href === "#/account" && /кто видит профиль/.test(text)));
  assert.ok(button(app, "Выйти"));
  t.location.hash = "#/account";
  t.render();
  assert.match(app.textContent, /Кабинет[^]*Реми[^]*К поиску матчей[^]*Скачать установщик[^]*Кто видит мой профиль[^]*Мои данные[^]*Выйти/);
  assert.doesNotMatch(app.textContent, /Импорт матчей|Медаль неизвестна|Ищем твои матчи/);
  await click(app, "Выйти");
  assert.deepEqual(t.location.assigned, ["/"]);
  t.S.me.consent = null;                               // согласие по-прежнему главнее кабинета
  t.render();
  assert.match(app.textContent, /Прежде чем начать/);
});

test("init: свой /u/<id>/ без снимка с меткой сервера — данные игрока не запрашиваются, в консоли пусто", async () => {
  const main = new Element("main"), byId = { app: main };
  main.dataset = { snapshot: "none" };
  const asked = [];
  const document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag), title: "",
    documentElement: {}, addEventListener() {}, getElementById: (id) => (byId[id] ??= new Element(id)) };
  const me = { account_id: 7, name: "Реми", lang: "ru", consent: "2026-12-10", beta: { seat: true } };
  const fetch = async (url) => {
    asked.push(url);
    return url === "/api/me" ? { ok: true, status: 200, json: async () => ({ user: me }) }
      : url === "/api/u/7/status" ? { ok: true, status: 200, json: async () => ({ ...SOURCE_DOWN, queued: false, retry: false }) }
        : { ok: false, status: 404, json: async () => ({}) };  // не в очереди: иначе настоящий опрос раз в 8 с держал бы тест
  };
  const load = new Function("document", "localStorage", "fetch", "location", "history", "window", app + "\nreturn { S, init };");
  const ui = load(document, { getItem: () => null, setItem() {}, removeItem() {} }, fetch,
    { hash: "", search: "", pathname: "/u/7/", assign() {} }, { replaceState() {} }, { scrollTo() {}, addEventListener() {} });
  const errors = [], old = console.error;
  console.error = (...a) => errors.push(a);
  try {
    await ui.init();
    await tick();
  } finally { console.error = old; }
  assert.deepEqual(asked.filter((u) => !u.startsWith("/api/")), []);
  assert.deepEqual(errors, []);
  assert.equal(ui.S.light, true);
  assert.match(main.textContent, /Источник данных OpenDota сейчас не отвечает/);
});

test("review part2: hasOwn guards, delete resets state, device revoke updates list, remember checkbox", () => {
  assert.match(app, /Object\.hasOwn\(S\.p\.heroes,\s*id\)/);
  assert.match(app, /Object\.hasOwn\(S\.draft\.heroes,\s*id\)/);
  assert.match(app, /remember\.checked\s*=\s*!!lsGet\(LKEY\.key\)/);
  assert.match(app, /me\.devices\s*=\s*\(me\.devices\s*\|\|\s*\[\]\)\.filter/);
  assert.match(app, /S\.me\s*=\s*null;\s*S\.sv\s*=\s*null;/);
});
