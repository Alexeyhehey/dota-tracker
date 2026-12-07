"use strict";

const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { test } = require("node:test");

const app = readFileSync(__dirname + "/../docs/app.js", "utf8").replace(/\r?\ninit\(\);\s*$/, "");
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
  setAttribute() {}
  addEventListener(event, fn) { this.events[event] = fn; }
  *walk() {
    yield this;
    for (const node of this.childNodes) if (node instanceof Element) yield* node.walk();
  }
}

Element.log = [];

function setup(responses = []) {
  const stored = new Map();
  Element.log.length = 0;
  const localStorage = {
    getItem: (k) => stored.get(k),
    setItem: (k, v) => stored.set(k, v),
    removeItem: (k) => stored.delete(k),
  };
  const foot = new Element("footer");
  const document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag),
    getElementById: () => foot };
  const requests = [];
  const fetch = async (_, req) => {
    requests.push(req);
    const next = responses.shift();
    if (next instanceof Error) throw next;
    if (next?.status) return { ok: false, status: next.status, headers: { get: () => next.retryAfter ?? null },
      text: async () => next.body || "" };
    return { ok: true, json: async () => ({ model: "фактическая", choices: [{ message: { content: next } }] }) };
  };
  const load = new Function("document", "localStorage", "fetch",
    app + "\nreturn { S, viewMatch, viewAb, viewHome, viewHero, checkReply, footer, " +
    "setSleep: (f) => { sleep = f; } };");
  const ui = load(document, localStorage, fetch);
  const delays = [];
  ui.setSleep(async (sec) => { delays.push(sec); });
  const arm = { model: "groq:configured", prompt: "v1" };
  ui.S.idx = {};
  ui.S.p = { matches: [{ id: 1, hero: 67, win: false, parsed: true, flags: [{ sev: "warn", text: "GPM 400" }] }],
    heroes: {}, overview: { mmr: {} } };
  ui.S.c = { heroes: { 67: ["Spectre"], 8: ["Juggernaut"] }, items: {}, cfg_heroes: { 67: {}, 8: {} } };
  ui.S.aiIn = { matches: { 1: facts }, arms: { A: arm, B: arm }, prompts: { v1: "Промпт" } };
  return { ...ui, stored, requests, foot, delays };
}

const find = (root, predicate) => [...root.walk()].find(predicate);
const button = (root, text) => find(root, (n) => n.tag === "button" && n.textContent === text);
const click = (root, text) => button(root, text).events.click();
const password = (root) => find(root, (n) => n.type === "password");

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
  const css = readFileSync(__dirname + "/../docs/style.css", "utf8");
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
