// Headless check of the GIRA interface (v0.3, profile lisboa): "Uso a GIRA" switch, the three parts on the map, start
// and end stations, the GIRA card (Elétrica / Clássica, verdict, warnings), the stations layer (off by default, out of
// service in another style), the "no station" message, and the cycling routes unchanged after switching GIRA off.
// Needs the backend (port 8000, profile lisboa) and `npm run dev` (port 5173) running, and Microsoft Edge.
// Basemap servers are never contacted (tile hosts blocked, style answered locally with an empty style).
//
//   node scripts/ui_check_gira.mjs <output dir> [width] [height] [tag]
import { spawn } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const outDir = process.argv[2] ?? "ui_check_out";
// optional: a local copy of a vector style (e.g. OpenFreeMap liberty) served for style requests, so the hybrid
// satellite labels can be checked; tiles, glyphs and sprites are still refused locally (never fetched)
const styleFile = process.argv[6] ?? null;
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
      const json = styleFile ? readFileSync(styleFile, "utf-8")
        : JSON.stringify({ version: 8, sources: {}, layers: [{ id: "bg", type: "background", paint: { "background-color": "#f4f4f2" } }] });
      const body = Buffer.from(json).toString("base64");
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
const cards = () => evaluate(`[...document.querySelectorAll('.card')].map(c => c.querySelector('.card-title').innerText.replace(/\\n/g,' ') + ' | ' + (c.innerText.match(/Distance\\n([^\\n]+)/)||[])[1] + ' | ' + ((c.innerText.match(/(?:Duration|Time)\\n([^\\n]+)/)||[])[1]))`);
const waitCards = async (n, text) => { for (let i = 0; i < 40; i++) { await sleep(400); if (await evaluate(`document.querySelectorAll('.card').length >= ${n} && document.querySelector('.panel').innerText.includes(${JSON.stringify(text)}) && !document.querySelector('.loading')`)) return true; } return false; };


const giraCard = () => evaluate(`document.querySelector('.gira-card')?.innerText.replace(/\\n/g,' | ').slice(0, 900) ?? null`);
const waitGira = async (text) => { for (let i = 0; i < 60; i++) { await sleep(400); if (await evaluate(`!!document.querySelector('.gira-card') && document.querySelector('.gira-card').innerText.includes(${JSON.stringify(text)}) && !document.querySelector('.loading')`)) return true; } return false; };
const setPoints = async (a, b) => {
  let p = await px(a[0], a[1]); await click(rect.x + p.x, rect.y + p.y); await sleep(500);
  p = await px(b[0], b[1]); await click(rect.x + p.x, rect.y + p.y);
};
const ROSSIO = [38.71395, -9.13940], CAMPO_GRANDE = [38.75980, -9.15800];

await front();
// 1. bicycle mode: the GIRA switch is there and off; the stations layer is off
await evaluate(`[...document.querySelectorAll('.mode-btn')].find(b => b.innerText.includes('Bicycle')).click()`); await sleep(800);
out.gira_switch_label = await evaluate(`document.querySelector('.gira-toggle')?.innerText ?? null`);
out.gira_switch_off_by_default = await evaluate(`document.querySelector('.gira-toggle input')?.checked === false`);
out.stations_layer_off_by_default = await evaluate(`window.__map.getLayoutProperty('gira-stations-on','visibility') === 'none' && [...document.querySelectorAll('.bike-net label')].some(l => l.innerText.includes('GIRA stations') && !l.querySelector('input').checked)`);

// 2. Rossio -> Campo Grande: normal cycling routes first (kept for the comparison after GIRA is switched off)
await evaluate(`(window.__map.fitBounds([[-9.168, 38.705], [-9.128, 38.765]], {duration: 0}), true)`); await sleep(1500);
await setPoints(ROSSIO, CAMPO_GRANDE);
await waitCards(2, "Track, lane or calm street");
out.bike_cards_before = await cards();

// 3. "Uso a GIRA": the GIRA card replaces the cycling cards; three parts on the map; start and end stations marked
await evaluate(`(document.querySelector('.gira-toggle input').click(), true)`);
out.gira_ok = await waitGira("Total with GIRA");
await sleep(1200);
out.gira_card = await giraCard();
out.gira_electric_default = await evaluate(`[...document.querySelectorAll('.gira-type button')].find(b => b.classList.contains('on'))?.innerText ?? null`);
out.gira_parts_on_map = await evaluate(`window.__map.querySourceFeatures('gira-trip').map(f => f.properties.part)`);
out.gira_parts_rendered = await evaluate(`window.__map.queryRenderedFeatures({layers: ['gira-walk', 'gira-bike']}).length`);
out.gira_station_markers = await evaluate(`[...document.querySelectorAll('.marker-gira')].map(m => m.title)`);
out.cycling_cards_hidden = await evaluate(`[...document.querySelectorAll('.card')].filter(c => !c.classList.contains('gira-card')).length === 0`);
out.cycling_routes_cleared = await evaluate(`window.__map.querySourceFeatures('routes').length === 0`);
await shot("1-gira-electric");

// 4. Clássica: slower ride
const bikeMin = async () => evaluate(`(document.querySelector('.gira-card').innerText.match(/GIRA bicycle[^\\n]*\\n([0-9]+) min/) || [])[1] ?? null`);
out.gira_bike_min_electric = await bikeMin();
await btn("Clássica");
await waitGira("clássica");
await sleep(500);
out.gira_bike_min_classic = await bikeMin();
out.gira_card_classic = await giraCard();
await shot("2-gira-classic");

// 5. stations layer: in service and out of service (Ameixoeira / Alta de Lisboa), legend with date and attribution
await evaluate(`([...document.querySelectorAll('.bike-net label')].find(l => l.innerText.includes('GIRA stations')).querySelector('input').click(), true)`);
for (let i = 0; i < 20; i++) { await sleep(500); if (await evaluate(`window.__map.querySourceFeatures('gira-stations').length > 0`)) break; }
await evaluate(`(window.__map.fitBounds([[-9.175, 38.770], [-9.140, 38.792]], {duration: 0}), true)`); await sleep(1800);
out.stations_rendered_on = await evaluate(`window.__map.queryRenderedFeatures({layers: ['gira-stations-on']}).length`);
out.stations_rendered_off = await evaluate(`window.__map.queryRenderedFeatures({layers: ['gira-stations-off']}).map(f => f.properties.id + ' ' + f.properties.name)`);
out.stations_legend = await evaluate(`document.querySelector('[aria-label="GIRA stations legend"]')?.innerText.replace(/\\n/g, ' | ') ?? null`);
const off = await evaluate(`(() => { const f = window.__map.queryRenderedFeatures({layers: ['gira-stations-off']})[0]; if (!f) return null; const p = window.__map.project(f.geometry.coordinates); return {x: p.x, y: p.y}; })()`);
if (off && W >= 720) { await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: rect.x + off.x, y: rect.y + off.y }); await sleep(600); }
out.station_popup = await evaluate(`document.querySelector('.gira-popup')?.innerText ?? null`);
await shot("3-stations-layer");
await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 3, y: 3 }); await sleep(300);

// 6. no station within 800 m (Monsanto): the message says how far the nearest one is
await evaluate(`(window.__map.fitBounds([[-9.195, 38.725], [-9.140, 38.756]], {duration: 0}), true)`); await sleep(1500);
await setPoints([38.7290, -9.1900], [38.7525, -9.1450]);
out.no_station_ok = await waitGira("away on foot");
out.no_station_card = await giraCard();
await shot("4-no-station");

// 7. GIRA off: the normal cycling routes, the same as before
await evaluate(`(window.__map.fitBounds([[-9.168, 38.705], [-9.128, 38.765]], {duration: 0}), true)`); await sleep(1200);
await setPoints(ROSSIO, CAMPO_GRANDE);
await waitGira("Total with GIRA");
await evaluate(`(document.querySelector('.gira-toggle input').click(), true)`);
await waitCards(2, "Track, lane or calm street");
out.bike_cards_after = await cards();
out.bike_cards_same = JSON.stringify(out.bike_cards_after) === JSON.stringify(out.bike_cards_before);
out.gira_trip_cleared = await evaluate(`window.__map.querySourceFeatures('gira-trip').length === 0 && document.querySelectorAll('.marker-gira').length === 0`);
await shot("5-bike-again");
out.consoleErrors = consoleErrors;
console.log(JSON.stringify(out, null, 1));
ws.close(); edge.kill();
