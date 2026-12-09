// Снимок страницы сайта через headless Chrome (CDP), без зависимостей. Нужен для снимков главной (tools/landing_shots.py).
// node tools/cdp_shot.mjs <url> <out.png|-> [--w 1280] [--h 860] [--dpr 2] [--ls ключ=значение ...]
//   [--panel "текст h2"] (ближайший section с таким заголовком) [--clip x,y,w,h] [--full] [--scroll] [--wait 3000] [--probe js]
// localStorage (dt_lang, dt_detail) ставится до загрузки страницы; кэш выключен (номер ?v= вечный).
// Путь к Chrome — переменная CHROME, иначе стандартный путь Windows.
import { spawn } from "node:child_process";
import { writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os"; import { join } from "node:path";
const a = process.argv.slice(2), url = a[0], out = a[1];
const opt = (k, d) => { const i = a.indexOf("--" + k); return i < 0 ? d : a[i + 1]; };
const ls = a.flatMap((v, i) => a[i - 1] === "--ls" ? [v.split("=")] : []);
const W = +opt("w", 1280), H = +opt("h", 860), DPR = +opt("dpr", 2), WAIT = +opt("wait", 3000);
const PANEL = opt("panel", null), CLIP = opt("clip", null), PROBE = opt("probe", null);
const port = 9300 + Math.floor(Math.random() * 500);
const chrome = spawn(process.env.CHROME || "C:/Program Files/Google/Chrome/Application/chrome.exe", ["--headless=new", "--disable-gpu",
  "--hide-scrollbars", `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "cdp-"))}`, "about:blank"]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let tgt; for (let i = 0; i < 100 && !tgt; i++) { await sleep(200);
  try { tgt = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === "page"); } catch {} }
const ws = new WebSocket(tgt.webSocketDebuggerUrl); await new Promise((r) => ws.onopen = r);
let id = 0; const wait = {}; ws.onmessage = (e) => { const m = JSON.parse(e.data); if (m.id && wait[m.id]) wait[m.id](m); };
const cmd = (method, params = {}) => new Promise((r) => { const n = ++id; wait[n] = r; ws.send(JSON.stringify({ id: n, method, params })); });
const ev = async (expr) => (await cmd("Runtime.evaluate", { expression: expr, returnByValue: true })).result.result.value;
await cmd("Page.enable"); await cmd("Runtime.enable"); await cmd("Network.enable"); await cmd("Network.setCacheDisabled", { cacheDisabled: true });
await cmd("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: DPR, mobile: W < 600 });
const origin = new URL(url).origin;
await cmd("Page.navigate", { url: origin + "/robots.txt" }); await sleep(600);
await ev(`localStorage.clear();${ls.map(([k, v]) => `localStorage.setItem(${JSON.stringify(k)},${JSON.stringify(v)});`).join("")}`);
await cmd("Page.navigate", { url }); await sleep(WAIT);
if (a.includes("--scroll")) {  // догрузить картинки loading="lazy" перед снимком всей страницы
  await ev(`(async()=>{for(let y=0;y<document.body.scrollHeight;y+=innerHeight/2){scrollTo(0,y);await new Promise(r=>setTimeout(r,120))}scrollTo(0,0)})()`);
  await sleep(2500);
}
if (a.includes("--scroll")) {  // картинки с loading="lazy" грузятся только у окна: пройти страницу до конца и вернуться
  const H2 = await ev("document.documentElement.scrollHeight");
  for (let y = 0; y < H2; y += H) { await ev(`scrollTo(0, ${y})`); await sleep(250); }
  await ev("scrollTo(0, 0)"); await sleep(800);
}
if (PROBE) { console.log(await ev(PROBE)); }
let clip;
if (PANEL) {
  clip = JSON.parse(await ev(`(()=>{const h=[...document.querySelectorAll("h2,h3")].find(e=>e.textContent.trim()===${JSON.stringify(PANEL)});
    const e=h.closest("section");e.scrollIntoView();const b=e.getBoundingClientRect();
    return JSON.stringify({x:b.x+scrollX,y:b.y+scrollY,width:b.width,height:b.height,scale:1})})()`));
} else if (CLIP) { const [x, y, w, h] = CLIP.split(",").map(Number); clip = { x, y, width: w, height: h, scale: 1 }; }
if (out !== "-") {
  const shot = await cmd("Page.captureScreenshot", { format: "png", captureBeyondViewport: a.includes("--full") || !!clip, ...(clip ? { clip } : {}) });
  writeFileSync(out, Buffer.from(shot.result.data, "base64")); console.log("ok", out, JSON.stringify(clip || {}));
}
ws.close(); chrome.kill();
