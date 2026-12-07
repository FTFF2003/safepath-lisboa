// Headless check of the cycling interface (v0.3 Phase 5, profile lisboa): walking route, bicycle button, cycling
// cards, elevation profile, cycling network layer and legend, cycling weight sliders, back to walking (same routes).
// Needs the backend (port 8000) and `npm run dev` (port 5173) running, and Microsoft Edge.
// Basemap servers are never contacted: their tile hosts are blocked and the style request is answered locally with
// an empty style (the tile policies prohibit automated clients).
//
//   node scripts/ui_check_bike.mjs <output dir> [width] [height] [tag] [local style JSON]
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

await front();
// 1. walking route Parque das Nações (Oriente) -> Areeiro
await evaluate(`(window.__map.fitBounds([[-9.140, 38.738], [-9.093, 38.772]], {duration: 0}), true)`); await sleep(1500);
let p = await px(38.7679, -9.0995); await click(rect.x + p.x, rect.y + p.y); await sleep(500);
p = await px(38.7425, -9.1336); await click(rect.x + p.x, rect.y + p.y);
await waitCards(3, "Most accessible");
out.walk_cards = await cards();
out.walk_profile = await evaluate(`!!document.querySelector('.profile svg path')`);
out.period_auto_note = await evaluate(`document.querySelector('.period-auto')?.innerText ?? null`);
out.period_selected = await evaluate(`document.querySelector('.controls .segmented button.on')?.innerText ?? null`);
out.walk_sliders = await evaluate(`[...document.querySelectorAll('.slider span')].map(s => s.innerText)`);
await shot("1-walk");

await front();
// 2. bicycle button: same origin and destination, cycling routes
await evaluate(`[...document.querySelectorAll('.mode-btn')].find(b => b.innerText.includes('Bicycle')).click()`);
await waitCards(2, "Track, lane or calm street");
out.bike_cards = await cards();
out.bike_card_text = await evaluate(`document.querySelector('.card')?.innerText.replace(/\\n/g,' | ').slice(0, 400)`);
out.bike_badge = await evaluate(`[...document.querySelectorAll('.warn-badge')].map(b => b.innerText)`);
out.bike_sliders = await evaluate(`[...document.querySelectorAll('.slider span')].map(s => s.innerText)`);
out.bike_step_free_hidden = await evaluate(`![...document.querySelectorAll('.weights label')].some(l => l.innerText.includes('Step-free'))`);
out.bike_network_off_by_default = await evaluate(`window.__map.getLayoutProperty('bike-network-segregated','visibility') === 'none' && !document.querySelector('.bike-net input').checked`);
await evaluate(`(document.querySelector('.bike-net input').click(), true)`);  // the user turns it on
for (let i = 0; i < 20; i++) { await sleep(500); if (await evaluate(`window.__map.querySourceFeatures('bike-network').length > 0`)) break; }
await sleep(1500);
out.bike_network_rendered = await evaluate(`window.__map.queryRenderedFeatures({layers:['bike-network-segregated','bike-network-shared_path','bike-network-painted_lane','bike-network-shared_calm']}).length`);
out.bike_legend = await evaluate(`[...document.querySelectorAll('.bike-net .legend-row')].map(r => r.innerText)`);
out.bike_profile = await evaluate(`document.querySelector('.profile')?.innerText.split('\\n')[0] ?? null`);
await shot("2-bike");

await front();
// 3. select the best-score card: the profile follows the selected route
await evaluate(`[...document.querySelectorAll('.card')][1]?.click()`); await sleep(800);
out.bike_profile_selected = await evaluate(`document.querySelector('.profile')?.innerText.split('\\n')[0] ?? null`);
await evaluate(`(document.querySelector('.profile')?.scrollIntoView(), true)`); await sleep(300);
await shot("3-bike-profile");

await front();
// 4. press the bicycle button again: back to walking, the same walking routes
await evaluate(`[...document.querySelectorAll('.mode-btn')].find(b => b.innerText.includes('Bicycle')).click()`);
await waitCards(3, "Most accessible");
out.walk_again_cards = await cards();
out.walk_same = JSON.stringify(out.walk_again_cards) === JSON.stringify(out.walk_cards);
out.bike_layer_hidden_in_walk = await evaluate(`window.__map.getLayoutProperty('bike-network-segregated','visibility')`);
await front();
// 5. linked hover: pointer along the elevation profile -> point and label on the map
out.default_theme = await evaluate(`document.querySelector('.controls select')?.value ?? null`);
await evaluate(`(document.querySelector('.profile')?.scrollIntoView({block: 'center'}), true)`); await sleep(400);
const prof = await evaluate(`(() => { const r = document.querySelector('.profile-svg').getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; })()`);
if (prof) {
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: prof.x + prof.w * 0.6, y: prof.y + prof.h * 0.5 });
  await sleep(600);
}
out.profile_hover_marker = await evaluate(`document.querySelector('.hover-marker .hover-label')?.textContent ?? null`);
out.profile_hover_line = await evaluate(`!!document.querySelector('.profile-svg circle')`);
await shot("4-profile-hover");

// 5b. touch: a finger dragged along the profile moves the point on the map (phone)
if (prof) {
  await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 2, y: 2 }); await sleep(300);
  await send("Emulation.setTouchEmulationEnabled", { enabled: true, maxTouchPoints: 1 });
  const ty = prof.y + prof.h * 0.5;
  await send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: prof.x + prof.w * 0.3, y: ty }] });
  await sleep(200);
  await send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: prof.x + prof.w * 0.45, y: ty }] });
  await sleep(500);
  out.touch_drag_marker = await evaluate(`document.querySelector('.hover-marker .hover-label')?.textContent ?? null`);
  await shot("4b-touch-drag");
  await send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
  await sleep(300);
  out.touch_end_clears = await evaluate(`!document.querySelector('.hover-marker')?.isConnected`);
  await send("Emulation.setTouchEmulationEnabled", { enabled: false });
}

await front();
// 6. linked hover: pointer over the selected route on the map -> point on the profile
await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: 5, y: 5 }); await sleep(300);
const mid = await evaluate(`(() => { const f = window.__map.querySourceFeatures('routes').find(f => f.properties.selected); if (!f) return null; const c = f.geometry.coordinates; const p = window.__map.project(c[Math.floor(c.length * 0.3)]); return {x: p.x, y: p.y}; })()`);
if (mid) { await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: rect.x + mid.x, y: rect.y + mid.y }); await sleep(700); }
out.map_hover_profile_point = await evaluate(`[...document.querySelectorAll('.profile-svg text')].map(t => t.textContent).find(t => t.includes('km ·')) ?? null`);
out.map_hover_marker = await evaluate(`document.querySelector('.hover-marker .hover-label')?.textContent ?? null`);
await shot("5-map-hover");

await front();
// 7. satellite theme: orthophotos + only the label layers of the vector style, white text with a dark halo
await evaluate(`(() => { const s = document.querySelector('.controls select'); const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set; set.call(s, 'satellite'); s.dispatchEvent(new Event('change', {bubbles: true})); return true; })()`);
for (let i = 0; i < 20; i++) { await sleep(500); if (await evaluate(`(window.__map.getStyle().layers || []).some(l => l.id === 'basemap')`)) break; }
await sleep(1500);
out.satellite_layers = await evaluate(`(() => { const ls = window.__map.getStyle().layers; const ours = ['basemap','highway-name-major','label_other','poi_r1','water_name_point_label']; return ls.filter(l => ours.includes(l.id) || l.type === 'symbol').map(l => l.id).slice(0, 20); })()`);
out.satellite_non_symbol_vector_layers = await evaluate(`window.__map.getStyle().layers.filter(l => l.source === 'openmaptiles' && l.type !== 'symbol').length`);
out.satellite_label_paint = await evaluate(`(() => { const l = window.__map.getStyle().layers.find(l => l.id === 'highway-name-major'); return l ? [l.paint['text-color'], l.paint['text-halo-color'], l.paint['text-halo-width']] : null; })()`);
out.satellite_routes_kept = await evaluate(`!!window.__map.getLayer('route-shortest') && window.__map.querySourceFeatures('routes').length`);
out.satellite_attribution_sources = await evaluate(`(() => { const st = window.__map.getStyle(); return Object.values(st.sources).map(s => s.attribution).filter(Boolean); })()`);
await shot("6-satellite-hybrid");
out.page_visible = await evaluate(`document.visibilityState`);
out.consoleErrors = consoleErrors;
console.log(JSON.stringify(out, null, 1));
ws.close(); edge.kill();
