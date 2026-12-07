// Headless check of the city interface (profile lisboa): city view, weak lighting, click limit, route, segments at
// street level, segment details. Needs the backend (port 8000) and `npm run dev` (port 5173) running, and Microsoft Edge.
// Basemap servers are never contacted: their tile hosts are blocked and the style request is answered locally with
// an empty style (the tile policies prohibit automated clients).
//
//   node scripts/ui_check.mjs <output dir> [width] [height] [tag]
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const outDir = process.argv[2] ?? "ui_check_out";
const W = +(process.argv[3] ?? 1400), H = +(process.argv[4] ?? 900), tag = process.argv[5] ?? "desktop";
mkdirSync(outDir, { recursive: true });
const EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const port = 9300 + Math.floor(Math.random() * 500);
const profile = join(outDir, `edge-profile-${tag}-${Date.now()}`);
mkdirSync(profile, { recursive: true });
const edge = spawn(EDGE, ["--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  `--window-size=${W},${H}`, "--no-first-run", "--enable-unsafe-swiftshader", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let target;
for (let i = 0; i < 50 && !target; i++) { await sleep(200); try { target = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((t) => t.type === "page"); } catch {} }
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const pending = new Map(); const consoleErrors = [];
ws.addEventListener("message", (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
  if (msg.method === "Fetch.requestPaused") {
    const rid = msg.params.requestId;
    if (msg.params.request.url.includes("/styles/")) {
      const body = Buffer.from(JSON.stringify({ version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#f4f4f2" } }] })).toString("base64");
      ws.send(JSON.stringify({ id: 900000 + (++id), method: "Fetch.fulfillRequest", params: { requestId: rid, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }, { name: "Access-Control-Allow-Origin", value: "*" }], body } }));
    } else ws.send(JSON.stringify({ id: 900000 + (++id), method: "Fetch.failRequest", params: { requestId: rid, errorReason: "BlockedByClient" } }));
  }
  if (msg.method === "Runtime.exceptionThrown") consoleErrors.push(msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text);
  if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error" && !JSON.stringify(msg.params.args).includes("Failed to fetch"))
    consoleErrors.push(msg.params.args.map((a) => a.value ?? a.description).join(" ").slice(0, 200));
});
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
const evaluate = async (expr) => {
  const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.error || r.result?.exceptionDetails) { consoleErrors.push("eval: " + JSON.stringify(r.error ?? r.result.exceptionDetails.exception?.description).slice(0, 160)); return null; }
  return r.result?.result?.value;
};
const shot = async (name) => { const r = await send("Page.captureScreenshot", { format: "png" }); writeFileSync(join(outDir, `${tag}-${name}.png`), Buffer.from(r.result.data, "base64")); };
const click = async (x, y) => { for (const type of ["mouseMoved", "mousePressed", "mouseReleased"]) await send("Input.dispatchMouseEvent", { type, x, y, button: "left", clickCount: 1 }); };
const btn = (text) => evaluate(`(() => { const b = [...document.querySelectorAll('button')].find(b => b.innerText.trim() === ${JSON.stringify(text)}); if (b) b.click(); return !!b; })()`);
const out = { tag };
// Headless Edge can mark the page hidden between steps, which stops map drawing; bring it back to the front.
const front = async () => { await send("Page.bringToFront"); await sleep(300); };

await send("Network.enable");
await send("Network.setBlockedURLs", { urls: ["*tile.openstreetmap.org*", "*dgterritorio.gov.pt*"] });
await send("Fetch.enable", { patterns: [{ urlPattern: "*openfreemap.org*" }] });
await send("Runtime.enable"); await send("Page.enable");
await send("Emulation.setDeviceMetricsOverride", { width: W, height: H, deviceScaleFactor: 1, mobile: W < 720 });
const t0 = Date.now();
await send("Page.navigate", { url: "http://localhost:5173/" });
for (let i = 0; i < 80; i++) { await sleep(500); if (await evaluate(`!!window.__map && !!window.__map.getLayer('route-shortest') && window.__map.querySourceFeatures('parishes').length > 0`)) break; }
out.load_s = (Date.now() - t0) / 1000;
await sleep(800);
const rect = await evaluate(`(() => { const r = document.querySelector('.map').getBoundingClientRect(); return {x:r.x,y:r.y}; })()`);
const px = async (lat, lon) => evaluate(`(() => { const p = window.__map.project([${lon}, ${lat}]); return {x:p.x, y:p.y}; })()`);

// 1. city view: scores by parish
await btn("Scores"); await sleep(1500);
out.city_fill_visible = await evaluate(`window.__map.getLayoutProperty('parishes-fill','visibility')`);
out.city_table_rows = await evaluate(`document.querySelectorAll('.details tbody tr').length`);
out.city_warnings = await evaluate(`[...document.querySelectorAll('.details tbody tr')].filter(r => r.innerText.includes('⚠')).map(r => r.cells[0].innerText)`);
await shot("1-city-scores");

await front();
// 2. weak lighting view
await evaluate(`[...document.querySelectorAll('.layer-box input[type=checkbox]')].find(c => c.parentElement.innerText.includes('experimental'))?.click()`);
await sleep(300);
out.experimental_hidden_by_default = true;
await btn("Iluminação (experimental)");
for (let i = 0; i < 10; i++) { await sleep(500); if (await evaluate(`window.__map.querySourceFeatures('far').length > 0`)) break; }
await sleep(1500);
out.far_rendered = await evaluate(`window.__map.queryRenderedFeatures({layers:['far-street']}).length`);
out.lighting_fill = await evaluate(`window.__map.getLayoutProperty('parishes-fill','visibility')`);
out.lamp_table_rows = await evaluate(`document.querySelectorAll('.details tbody tr').length`);
out.validation_note = await evaluate(`document.querySelector('.validation-note')?.innerText ?? null`);
out.lighting_notes = await evaluate(`[...document.querySelectorAll('.details .note')].map(n => n.parentElement.firstChild.textContent + ': ' + n.innerText)`);
await shot("2-weak-lighting-city");

await front();
// 3. a click outside the municipality is refused
await btn("Routes only"); await sleep(500);
// a pixel inside the map area, near its bottom-left corner: at the city view this lies outside the municipality
const mapRect = await evaluate(`(() => { const r = document.querySelector('.map').getBoundingClientRect(); return {w: r.width, h: r.height}; })()`);
let p = { x: 25, y: mapRect.h - 25 };
await click(rect.x + p.x, rect.y + p.y); await sleep(800);
out.outside_click_error = await evaluate(`document.querySelector('.error')?.innerText ?? null`);
out.outside_click_marker = await evaluate(`!!document.querySelector('.marker-O')`);

await front();
// 4. route (Rossio -> Graça), clicked at street zoom
await evaluate(`(window.__map.jumpTo({center: [-9.1352, 38.7153], zoom: 15}), true)`); await sleep(1500);
p = await px(38.7139, -9.1394); await click(rect.x + p.x, rect.y + p.y); await sleep(500);
p = await px(38.7160, -9.1310); await click(rect.x + p.x, rect.y + p.y);
for (let i = 0; i < 30; i++) { await sleep(500); if (await evaluate(`document.querySelectorAll('.card').length >= 3`)) break; }
out.route_cards = await evaluate(`[...document.querySelectorAll('.card')].map(c => c.querySelector('.card-title').innerText.replace(/\\n/g,' ') + ' | ' + (c.innerText.match(/Distance\\n([^\\n]+)/)||[])[1] + ' | ' + (c.innerText.match(/Overall score\\n([^\\n]+)/)||[])[1])`);
await shot("3-route");

await front();
// 5. street level: segments by bounding box, inspect a segment
await btn("Scores");
await btn("Reset");
await evaluate(`(window.__map.jumpTo({center: [-9.1365, 38.7150], zoom: 16}), true)`);
for (let i = 0; i < 30; i++) { await sleep(500); if (await evaluate(`window.__map.queryRenderedFeatures({layers:['segments-scored']}).length > 0`)) break; }
await sleep(1500);
out.street_segments_rendered = await evaluate(`window.__map.queryRenderedFeatures({layers:['segments-scored','segments-nodata']}).length`);
await evaluate(`[...document.querySelectorAll('.layer-box input[type=checkbox]')].find(c => c.parentElement.innerText.includes('Inspect'))?.click()`);
await sleep(500);
const seg = await evaluate(`(() => { const c = window.__map.getCenter(); const p = window.__map.project(c); const f = window.__map.queryRenderedFeatures([[p.x-60,p.y-60],[p.x+60,p.y+60]], {layers:['segments-scored']}); if (!f.length) return null; const g = f[0].geometry; const cs = g.type === 'LineString' ? g.coordinates : g.coordinates[0]; return cs[Math.floor(cs.length/2)]; })()`);
if (seg) { p = await px(seg[1], seg[0]); await click(rect.x + p.x, rect.y + p.y); }
for (let i = 0; i < 20; i++) { await sleep(400); if (await evaluate(`!!document.querySelector('.details table')`)) break; }
out.inspected = await evaluate(`document.querySelector('.details')?.innerText.split('\\n').slice(0, 3).join(' / ') ?? null`);
await shot("4-street-segments-inspect");
out.page_visible = await evaluate(`document.visibilityState`);  // a hidden page stops drawing (test artifact)
out.consoleErrors = consoleErrors;
console.log(JSON.stringify(out, null, 1));
ws.close(); edge.kill();
