// Caption Editor: storyboard + timeline + style menu for bilingual burned-in captions.
// Run: node app/server.mjs   →  http://localhost:4560   (the "Caption Editor" app does this for you)
//
// Everything a person makes lives in their "Caption Editor" folder (CAPTION_EDITOR_HOME, default ~/Caption Editor):
//   Videos/<video name>/raw/<the video>        a copy of the video they opened
//   Videos/<video name>/done/                  exports: <name> (captioned).mp4, <name> (captions only).mov
//   Videos/<video name>/.editor/               captions.json, style.json, meta.json (the editor's own files)
//   Videos/<video name>/.editor/preview.mp4    a light copy only the page plays (see previewOf); exports always use the video in raw/
//   .settings/default-style.json               the look saved with "Save as default"
// Export runs app/render.py; "Show in Finder" opens the done folder on the new file.
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { pipeline } from "node:stream/promises";
import { fileURLToPath } from "node:url";

const APP = path.dirname(fileURLToPath(import.meta.url));
const HOME = process.env.CAPTION_EDITOR_HOME || path.join(os.homedir(), "Caption Editor");
const VIDEOS = path.join(HOME, "Videos");
const SETTINGS = path.join(HOME, ".settings");
const PORT = Number(process.env.PORT || 4560);
fs.mkdirSync(VIDEOS, { recursive: true }); fs.mkdirSync(SETTINGS, { recursive: true });

const FONTS = JSON.parse(fs.readFileSync(path.join(APP, "fonts.json"), "utf8"));
const PRESETS = JSON.parse(fs.readFileSync(path.join(APP, "presets.json"), "utf8"));
// the renderer's own Python (made by install.sh), or the Mac's python3
const PYTHON = [path.join(APP, ".venv/bin/python")].find((p) => fs.existsSync(p)) || "python3";
const VIDEO_RE = /\.(mp4|mov|m4v)$/i;
const TYPES = { ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/quicktime" };

// the look a person saved as their default; new videos start with it, "Reset to default" returns to it
const DEFAULT_STYLE = path.join(SETTINGS, "default-style.json");
// the Claude API key for Create captions: kept only on this Mac, readable by this user only, never sent to the page
const KEY_FILE = path.join(SETTINGS, "claude-key");
const WORDS_FILE = path.join(SETTINGS, "names-and-words.txt"); // names Create captions should listen for (Rambo, ButcherBox…)
const claudeWords = () => (fs.existsSync(WORDS_FILE) ? fs.readFileSync(WORDS_FILE, "utf8").trim() : "");
const EXPORT_DIR_FILE = path.join(SETTINGS, "export-folder.txt"); // the folder the last export was saved in: the next one starts there
const claudeKey = () => (fs.existsSync(KEY_FILE) ? fs.readFileSync(KEY_FILE, "utf8").trim() : "");
const readJSON = (f) => JSON.parse(fs.readFileSync(f, "utf8"));
const defaultStyle = () => (fs.existsSync(DEFAULT_STYLE) ? readJSON(DEFAULT_STYLE) : Object.values(PRESETS)[0]);
// Write via a temp file so a half-written JSON never replaces the real one.
const save = (file, data) => { fs.writeFileSync(file + ".tmp", JSON.stringify(data, null, 1)); fs.renameSync(file + ".tmp", file); };

// a font that isn't where fonts.json says (fonts move between macOS versions): look for the same file name
const FONT_DIRS = ["/System/Library/Fonts", "/Library/Fonts", path.join(os.homedir(), "Library/Fonts"), "/System/Library/AssetsV2"];
const fontCache = new Map();
function fontPath(file) {
  const want = file.startsWith("/") ? file : path.join(APP, file);
  if (fs.existsSync(want)) return want;
  if (!fontCache.has(file)) {
    const name = path.basename(want); let found = null;
    for (const d of FONT_DIRS) {
      try { const hit = fs.readdirSync(d, { recursive: true }).find((f) => path.basename(String(f)) === name); if (hit) { found = path.join(d, String(hit)); break; } } catch {}
    }
    fontCache.set(file, found);
  }
  return fontCache.get(file);
}

// ---------- videos ("projects"): one folder each, id = the folder's name ----------
const validId = (id) => typeof id === "string" && id.length > 0 && id.length <= 120 && !/[\/\\:]/.test(id) && !id.startsWith(".");
function project(id) {
  if (!validId(id)) return null;
  const dir = path.join(VIDEOS, id), ed = path.join(dir, ".editor");
  if (!fs.existsSync(path.join(ed, "meta.json"))) return null;
  const meta = readJSON(path.join(ed, "meta.json"));
  const raw = path.join(dir, "raw");
  const f = fs.existsSync(raw) && fs.readdirSync(raw).find((n) => VIDEO_RE.test(n) && !n.startsWith("."));
  return { id, name: meta.name, created: meta.created, dir, video: f && path.join(raw, f), caps: path.join(ed, "captions.json"),
           style: path.join(ed, "style.json"), cuts: path.join(ed, "cuts.json"), exportDir: path.join(dir, "done") };
}
const run = (cmd, args) => new Promise((ok, fail) => {
  const ch = spawn(cmd, args), out = [];
  ch.stdout.on("data", (d) => out.push(d)); ch.on("error", fail);
  ch.on("close", (code) => (code === 0 ? ok(Buffer.concat(out)) : fail(new Error(`${cmd} failed`))));
});
async function mediaInfo(pr) {
  const file = path.join(pr.dir, ".editor/media.json"), st = fs.statSync(pr.video), stamp = `${st.size}-${st.mtimeMs}`;
  if (fs.existsSync(file)) { const m = readJSON(file); if (m.stamp === stamp) return m; }
  let fps = 30;
  try {
    const r = JSON.parse(String(await run("ffprobe", ["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=avg_frame_rate,r_frame_rate", "-of", "json", pr.video]))).streams[0];
    const f = (x) => { const [a, b] = String(x || "").split("/").map(Number); return a && b ? a / b : 0; };
    fps = f(r.r_frame_rate) || f(r.avg_frame_rate) || 30; if (fps > 120) fps = f(r.avg_frame_rate) || 30;
  } catch {}
  const RATE = 100, SR = 8000, per = SR / RATE; let peaks = [];
  try {
    const pcm = await run("ffmpeg", ["-v", "error", "-i", pr.video, "-vn", "-ac", "1", "-ar", String(SR), "-f", "s16le", "-"]);
    const n = Math.floor(pcm.length / 2), count = Math.ceil(n / per);
    for (let i = 0; i < count; i++) {
      let m = 0; for (let j = i * per; j < Math.min(n, (i + 1) * per); j++) { const v = Math.abs(pcm.readInt16LE(j * 2)); if (v > m) m = v; }
      peaks.push(m);
    }
    const top = Math.max(1, ...peaks.slice().sort((a, b) => a - b).slice(Math.floor(peaks.length * 0.995))); // ignore the odd spike
    peaks = peaks.map((v) => Math.min(1, +(v / top).toFixed(3)));
  } catch { peaks = []; }
  const m = { stamp, fps: +fps.toFixed(4), rate: RATE, peaks }; save(file, m); return m;
}
// ---------- the preview copy ----------
// Many exported videos hold a full picture only every 5-10 seconds. Jumping to a caption then makes the browser work through
// all the frames since the last one before it can play: the picture freezes and there's no sound. For those videos the page
// plays a light copy with a full picture every half second instead. Same frames at the same times; exports never use it.
const MAX_GAP = 1.5; // seconds between full pictures that still jump quickly
const previews = new Map(); // project folder → { stamp, state: "making" | "ready" | "none", progress, child }
const previewFile = (pr) => path.join(pr.dir, ".editor/preview.mp4");
function previewOf(pr) {
  const st = fs.statSync(pr.video), stamp = `${st.size}-${st.mtimeMs}`, have = previews.get(pr.dir);
  if (have?.stamp === stamp) return have;
  have?.child?.kill("SIGKILL");
  const job = { stamp, state: "making", progress: 0, child: null, stopped: false }; previews.set(pr.dir, job);
  makePreview(pr, job).catch((e) => { job.state = "none"; if (!job.stopped) console.error("preview:", e.message); }); // no copy: the page keeps playing the video itself
  return job;
}
async function makePreview(pr, job) {
  const out = previewFile(pr), info = path.join(pr.dir, ".editor/preview.json"), part = path.join(pr.dir, ".editor/preview.part.mp4");
  try { const m = readJSON(info); if (m.stamp === job.stamp && (!m.needed || fs.existsSync(out))) { job.state = m.needed ? "ready" : "none"; return; } } catch {}
  const probe = async (...a) => String(await run("ffprobe", ["-v", "error", "-select_streams", "v:0", ...a, pr.video]));
  let last = 0, end = 0, gap = 0;
  for (const l of (await probe("-read_intervals", "%+60", "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0")).split("\n")) {
    const [t, flags] = l.split(","); if (!Number.isFinite(parseFloat(t))) continue;
    end = Math.max(end, +t); if (flags?.includes("K")) { gap = Math.max(gap, +t - last); last = +t; }
  }
  gap = Math.max(gap, end - last);
  if (job.stopped) throw new Error("stopped");
  if (gap <= MAX_GAP) { save(info, { stamp: job.stamp, needed: false }); job.state = "none"; return; }
  const [length, { fps }] = [parseFloat(await probe("-show_entries", "format=duration", "-of", "csv=p=0")) || 0, await mediaInfo(pr)];
  if (job.stopped) throw new Error("stopped");
  await new Promise((ok, fail) => {
    const ch = job.child = spawn("ffmpeg", ["-v", "error", "-y", "-nostats", "-progress", "pipe:1", "-i", pr.video, "-map", "0:v:0", "-map", "0:a:0?",
      "-vf", "scale=w='if(gt(iw,ih),-2,trunc(min(1080,iw)/2)*2)':h='if(gt(iw,ih),trunc(min(1080,ih)/2)*2,-2)',format=yuv420p", "-fps_mode", "passthrough",
      "-c:v", "h264_videotoolbox", "-b:v", "10M", "-g", String(Math.max(1, Math.round(fps / 2))), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", part]);
    let err = "";
    ch.stdout.on("data", (d) => { const m = [...String(d).matchAll(/out_time_us=(\d+)/g)].at(-1); if (m && length) job.progress = Math.min(1, m[1] / 1e6 / length); });
    ch.stderr.on("data", (d) => { err = (err + d).slice(-2000); });
    ch.on("error", fail); ch.on("close", (code) => (code === 0 && !job.stopped ? ok() : fail(new Error(err || "stopped"))));
  }).catch((e) => { fs.rmSync(part, { force: true }); throw e; });
  fs.renameSync(part, out); save(info, { stamp: job.stamp, needed: true }); job.child = null; job.state = "ready";
}
// before a video's folder is renamed or removed: its unfinished copy is dropped (it starts again when the video is next opened)
function stopPreview(pr) { const j = previews.get(pr.dir); if (j) { j.stopped = true; j.child?.kill("SIGKILL"); previews.delete(pr.dir); } }

function listProjects() {
  return fs.readdirSync(VIDEOS).map(project).filter((p) => p?.video)
    .map(({ id, name, created }) => ({ id, name, created })).sort((a, b) => (b.created || 0) - (a.created || 0));
}
// a folder name Finder shows nicely: the video's own name, made unique ("Interview", "Interview 2", …)
function newFolderName(file) {
  const base = file.replace(VIDEO_RE, "").replace(/[\/\\:]/g, "-").replace(/^\.+/, "").trim().slice(0, 80) || "Video";
  let name = base, n = 2;
  while (fs.existsSync(path.join(VIDEOS, name))) name = `${base} ${n++}`;
  return name;
}

// ---------- exports ----------
let render = { running: false, project: null, kind: null, log: "", notes: [], file: null, path: null, out: "", error: null, started: 0, child: null, cancelled: false };
// a short, readable reason for a failed export (the full log goes to ~/Caption Editor/.settings/last-export.log)
function reason(log, code) {
  if (/ffmpeg/.test(log) && /(not found|No such file|ENOENT)/.test(log)) return "ffmpeg isn't installed: run the installer again";
  if (/No module named|ENOENT|No such file or directory: .*(models|runtime)/.test(log)) return "some tools aren't installed: run the installer again";
  const font = /Font not found on this Mac: ([^.{}\n]+)/.exec(log); if (font) return `the font ${font[1]} isn't on this Mac: pick another font`;
  if (/No space left/.test(log)) return "the disk is full";
  if (/Nothing left to export/.test(log)) return "every part of the video is deleted: ⌘Z brings it back";
  if (/AuthenticationError|invalid x-api-key/i.test(log)) return "the Claude key isn't working: check it in Settings";
  if (/credit balance is too low/i.test(log)) return "your Claude account is out of credit: add some at console.anthropic.com";
  if (/APIConnectionError|ConnectError|nodename nor servname/i.test(log)) return "couldn't reach Claude: check the internet connection";
  if (/RateLimitError|OverloadedError|overloaded/i.test(log)) return "Claude is busy right now: try again in a minute";
  return `error ${code}`;
}

// ---------- http ----------
const json = (res, code, data) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(data)); };
const body = (req) => new Promise((ok, bad) => {
  const c = []; req.on("data", (d) => c.push(d)); req.on("error", bad);
  req.on("end", () => { try { ok(JSON.parse(Buffer.concat(c).toString())); } catch (e) { bad(e); } });
});
// the browser drops a request each time the video jumps: close the file then, or every jump leaves one open
function send(res, stream) { res.on("close", () => stream.destroy()); stream.on("error", () => res.destroy()); stream.pipe(res); }
function serveFile(req, res, file, type) {
  let stat; try { stat = fs.statSync(file); } catch { res.writeHead(404); return res.end("not found"); }
  const m = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range || "");
  if (m && (m[1] || m[2])) { // the video player asks for pieces of the file
    const start = m[1] ? Number(m[1]) : Math.max(0, stat.size - Number(m[2]));
    const end = m[1] && m[2] ? Math.min(Number(m[2]), stat.size - 1) : stat.size - 1;
    if (start > end || start >= stat.size) { res.writeHead(416, { "content-range": `bytes */${stat.size}` }); return res.end(); }
    res.writeHead(206, { "content-type": type, "content-length": end - start + 1, "accept-ranges": "bytes", "content-range": `bytes ${start}-${end}/${stat.size}` });
    return send(res, fs.createReadStream(file, { start, end }));
  }
  res.writeHead(200, { "content-type": type, "content-length": stat.size, "accept-ranges": "bytes", ...(type.startsWith("text/html") ? { "cache-control": "no-store" } : {}) });
  send(res, fs.createReadStream(file));
}
const STATIC = { "/": ["index.html", "text/html; charset=utf-8"], "/index.html": ["index.html", "text/html; charset=utf-8"],
  "/safe-zone.png": ["safe-zone.png", "image/png"], "/fonts.json": ["fonts.json", "application/json"], "/presets.json": ["presets.json", "application/json"] };

http.createServer(async (req, res) => {
  const url = new URL(req.url, "http://x");
  const p = decodeURIComponent(url.pathname);
  const pr = project(url.searchParams.get("p") || "");
  try {
    if (STATIC[p]) return serveFile(req, res, path.join(APP, STATIC[p][0]), STATIC[p][1]);
    const fm = p.match(/^\/font\/(latin|cjk)\/(.+)$/);
    if (fm) { // only files listed in fonts.json are served
      const spec = Object.hasOwn(FONTS[fm[1]], fm[2]) && FONTS[fm[1]][fm[2]];
      const f = spec && fontPath(spec.file);
      if (!f) { res.writeHead(404); return res.end(); }
      return serveFile(req, res, f, "font/ttf");
    }

    if (p === "/api/projects") return json(res, 200, listProjects());
    // which version of the editor is installed: a page left open from before an update reloads itself
    if (p === "/api/version") { let v = ""; try { v = String(fs.statSync(path.join(APP, "index.html")).mtimeMs); } catch {} return json(res, 200, { v }); }
    if (p === "/api/key" && req.method === "GET") { const k = claudeKey(); return json(res, 200, { set: !!k, end: k.slice(-4), words: claudeWords() }); }
    if (p === "/api/words" && req.method === "PUT") { fs.writeFileSync(WORDS_FILE, String((await body(req)).words || "").slice(0, 2000)); return json(res, 200, { ok: true }); }
    if (p === "/api/key" && req.method === "PUT") {
      const k = String((await body(req)).key || "").trim();
      if (!/^sk-ant-[\w-]{20,}$/.test(k)) return json(res, 400, { error: "That doesn't look like a Claude API key (it starts with sk-ant-)." });
      fs.writeFileSync(KEY_FILE, k, { mode: 0o600 }); fs.chmodSync(KEY_FILE, 0o600);
      return json(res, 200, { set: true, end: k.slice(-4) });
    }
    if (p === "/api/key" && req.method === "DELETE") { fs.rmSync(KEY_FILE, { force: true }); return json(res, 200, { set: false }); }
    if (p === "/api/default-style" && req.method === "GET") return json(res, 200, { style: defaultStyle(), saved: fs.existsSync(DEFAULT_STYLE) });
    if (p === "/api/default-style" && req.method === "PUT") {
      const st = await body(req);
      if (!st?.en || !st?.zh || !st?.position) return json(res, 400, { error: "not a style" });
      save(DEFAULT_STYLE, st); return json(res, 200, { ok: true });
    }
    // Open a video: the browser streams the file here; it becomes Videos/<name>/raw/<file>, with no captions yet.
    if (p === "/api/open" && req.method === "POST") {
      const name = path.basename(url.searchParams.get("name") || "video.mp4").slice(0, 200);
      if (!VIDEO_RE.test(name)) return json(res, 400, { error: "Please choose an MP4 or MOV video" });
      const id = newFolderName(name), dir = path.join(VIDEOS, id);
      for (const d of ["raw", "done", ".editor"]) fs.mkdirSync(path.join(dir, d), { recursive: true });
      try { await pipeline(req, fs.createWriteStream(path.join(dir, "raw", name))); if (!req.complete) throw new Error("upload stopped"); }
      catch { fs.rmSync(dir, { recursive: true, force: true }); return json(res, 400, { error: "The video didn't finish copying. Try again." }); }
      save(path.join(dir, ".editor/captions.json"), []);
      save(path.join(dir, ".editor/style.json"), defaultStyle());
      save(path.join(dir, ".editor/meta.json"), { name: id, created: Date.now() }); // shown as its folder's name, so two "Interview"s stay apart
      return json(res, 200, { id });
    }

    if (!pr && (p.startsWith("/api/") || p === "/video")) return json(res, 404, { error: "no such video" });
    if (p === "/api/project" && req.method === "GET") { // saved: when the edit was last written to disk, for the save badge
      const saved = Math.max(0, ...[pr.caps, pr.style, pr.cuts].map((f) => { try { return fs.statSync(f).mtimeMs; } catch { return 0; } }));
      return json(res, 200, { id: pr.id, name: pr.name, dir: pr.dir, saved: saved || null });
    }
    if (p === "/video") return serveFile(req, res, pr.video, TYPES[path.extname(pr.video).toLowerCase()] || "video/mp4");
    if (p === "/preview") return serveFile(req, res, previewFile(pr), "video/mp4");
    if (p === "/api/preview" && req.method === "GET") { const { state, progress, stamp } = previewOf(pr); return json(res, 200, { state, progress, stamp }); }
    if (p === "/api/captions" && req.method === "GET") return json(res, 200, readJSON(pr.caps));
    if (p === "/api/style" && req.method === "GET") return json(res, 200, readJSON(pr.style));
    if (p === "/api/captions" && req.method === "PUT") {
      const caps = await body(req);
      if (!Array.isArray(caps)) return json(res, 400, { error: "expected a list" });
      caps.sort((a, b) => a.start - b.start);
      for (const c of caps) for (const k of Object.keys(c)) if (k.startsWith("_")) delete c[k];
      save(pr.caps, caps); return json(res, 200, { ok: true });
    }
    if (p === "/api/style" && req.method === "PUT") { save(pr.style, await body(req)); return json(res, 200, { ok: true }); }
    // frame rate and the sound's loudness (100 peaks a second) for the timeline; worked out once per video, then kept
    if (p === "/api/media" && req.method === "GET") return json(res, 200, await mediaInfo(pr));
    // the video track: parts taken out ({cuts: [[start, end], …]} in the video's own seconds; the export leaves them out) and where it's split
    if (p === "/api/cuts" && req.method === "GET") return json(res, 200, fs.existsSync(pr.cuts) ? readJSON(pr.cuts) : []);
    if (p === "/api/cuts" && req.method === "PUT") {
      const b = await body(req), list = Array.isArray(b) ? b : b?.cuts, splits = Array.isArray(b) ? [] : b?.splits ?? [];
      const ok = Array.isArray(list) && list.every((c) => Array.isArray(c) && c.length === 2 && c.every(Number.isFinite) && c[0] < c[1])
        && Array.isArray(splits) && splits.every(Number.isFinite);
      if (!ok) return json(res, 400, { error: "bad cuts" });
      save(pr.cuts, { cuts: list, splits }); return json(res, 200, { ok: true });
    }

    // rename a video (the top left): its folder and the name its exports start with
    if (p === "/api/project" && req.method === "PUT") {
      const want = String((await body(req)).name || "").replace(/[\/\\:]/g, "-").replace(/\s+/g, " ").replace(/^[.\s]+/, "").trim().slice(0, 80);
      if (!want) return json(res, 400, { error: "Type a name first" });
      if (render.running && render.project === pr.id) return json(res, 409, { error: "Wait until the export finishes, then rename it" });
      if (want !== pr.id) {
        const to = path.join(VIDEOS, want);
        if (want.toLowerCase() !== pr.id.toLowerCase() && fs.existsSync(to)) return json(res, 409, { error: `There's already a video called "${want}"` });
        stopPreview(pr); fs.renameSync(pr.dir, to);
        if (render.project === pr.id) render.project = want;
      }
      const mf = path.join(VIDEOS, want, ".editor/meta.json"); save(mf, { ...readJSON(mf), name: want });
      return json(res, 200, { id: want, name: want });
    }
    // where to save an export: the Mac's own Save window, with the name and the last folder filled in (Return keeps them)
    if (p === "/api/export/choose" && req.method === "POST") {
      if (render.running) return json(res, 409, { error: "already exporting" });
      const overlay = url.searchParams.get("kind") === "overlay";
      const base = pr.name.replace(/[\/\\:]+/g, "-").replace(/^[.\s]+|[.\s]+$/g, "") || "Video";
      const name = overlay ? `${base} (captions only).mov` : `${base} (captioned).mp4`;
      let dir = fs.existsSync(EXPORT_DIR_FILE) ? fs.readFileSync(EXPORT_DIR_FILE, "utf8").trim() : "";
      if (!dir || !fs.existsSync(dir)) { dir = pr.exportDir; fs.mkdirSync(dir, { recursive: true }); }
      let out = process.env.CAPTION_EDITOR_TEST_SAVE_TO; // tests only: skip the window
      if (!out) {
        const script = ["on run argv", "activate", "set f to choose file name with prompt (item 1 of argv) default name (item 2 of argv) default location (POSIX file (item 3 of argv) as alias)",
                        "return POSIX path of f", "end run"];
        try { out = String(await run("osascript", [...script.flatMap((l) => ["-e", l]), overlay ? "Save the captions as" : "Save the video as", name, dir])).trim(); }
        catch { return json(res, 200, { cancelled: true }); }
      }
      if (!path.isAbsolute(out)) return json(res, 400, { error: "That isn't a place on this Mac" });
      if (!/\.(mp4|mov)$/i.test(out)) out += overlay ? ".mov" : ".mp4"; // the name typed without .mp4
      else if (overlay && /\.mp4$/i.test(out)) out = out.replace(/\.mp4$/i, ".mov"); // captions only keep their transparency in a .mov
      if (!fs.existsSync(path.dirname(out))) return json(res, 400, { error: "That folder doesn't exist" });
      fs.writeFileSync(EXPORT_DIR_FILE, path.dirname(out));
      return json(res, 200, { path: out, file: path.basename(out), folder: path.basename(path.dirname(out)) });
    }
    if (p === "/api/export" && req.method === "POST") {
      if (render.running) return json(res, 409, { error: "already exporting" });
      const kind = ["overlay", "captions"].includes(url.searchParams.get("kind")) ? url.searchParams.get("kind") : "video";
      const sent = kind === "captions" ? {} : await body(req).catch(() => ({}));
      if (kind !== "captions" && !("to" in (sent || {}))) return json(res, 426, { error: "reload" }); // a page from before an update
      const want = String(sent?.to || "");
      const out = want && path.isAbsolute(want) && /\.(mp4|mov)$/i.test(want) && fs.existsSync(path.dirname(want)) ? want : "";
      render = { running: true, project: pr.id, kind, log: "", notes: [], file: null, path: null, out, error: null, started: Date.now(), child: null, cancelled: false };
      // its own process group, so Cancel stops ffmpeg too
      // "captions" = Create captions (transcribe.py: listen with SenseVoice, translate with Qwen); the others export
      const args = kind === "captions" ? [path.join(APP, "transcribe.py"), pr.dir] : [path.join(APP, "render.py"), pr.dir, ...(kind === "overlay" ? ["--overlay"] : []), ...(out ? ["--out", out] : [])];
      const env = { ...process.env }; delete env.ANTHROPIC_API_KEY;
      if (kind === "captions") { env.ANTHROPIC_API_KEY = claudeKey(); env.CAPTION_WORDS = claudeWords(); }
      const child = spawn(PYTHON, args, { cwd: APP, detached: true, env });
      render.child = child;
      const onData = (d) => { render.log = (render.log + d).slice(-8000); for (const m of String(d).matchAll(/^NOTE (.+)$/gm)) if (!render.notes.includes(m[1])) render.notes.push(m[1]); };
      child.stdout.on("data", onData); child.stderr.on("data", onData);
      child.on("error", (e) => { render.log += String(e); });
      child.on("close", (code) => {
        render.running = false; render.child = null;
        const m = render.log.match(/-> (.+\.(mp4|mov|json))/);
        if (render.cancelled) render.error = "cancelled";
        else if (code === 0 && m) { render.path = m[1].trim(); render.file = path.basename(render.path); }
        else { render.error = reason(render.log, code); fs.writeFileSync(path.join(SETTINGS, "last-export.log"), render.log); }
        if (render.cancelled && fs.existsSync(pr.exportDir)) // a cancelled export leaves half-written files behind: tidy them
          for (const n of fs.readdirSync(pr.exportDir)) if (n.startsWith(".partial-") || n.startsWith(".overlays")) fs.rmSync(path.join(pr.exportDir, n), { recursive: true, force: true });
        if (render.cancelled && render.out) fs.rmSync(path.join(path.dirname(render.out), ".partial-" + path.basename(render.out)), { force: true });
      });
      return json(res, 200, { ok: true });
    }
    if (p === "/api/export/cancel" && req.method === "POST") {
      if (render.running && render.child && render.project === pr.id) {
        render.cancelled = true;
        try { process.kill(-render.child.pid, "SIGTERM"); } catch { render.child.kill("SIGTERM"); }
      }
      return json(res, 200, { ok: true });
    }
    if (p === "/api/export" && req.method === "GET") {
      const mine = render.project === pr.id;
      return json(res, 200, { running: render.running && mine, busy: render.running && !mine, kind: mine ? render.kind : null, file: mine ? render.file : null, folder: mine && render.path ? path.basename(path.dirname(render.path)) : null,
                              error: mine ? render.error : null, notes: mine ? render.notes : [], seconds: render.started ? Math.round((Date.now() - render.started) / 1000) : 0,
                              progress: mine ? Number((render.log.match(/PROGRESS ([\d.]+)(?![\s\S]*PROGRESS)/) || [])[1] || 0) : 0 });
    }
    if (p === "/api/transcript" && req.method === "GET") { // what Create captions made; the editor puts it in place (⌘Z undoes)
      const f = path.join(pr.dir, ".editor/transcript.json");
      return fs.existsSync(f) ? json(res, 200, readJSON(f)) : json(res, 404, { error: "no captions made yet" });
    }
    if (p === "/api/reveal" && req.method === "POST") { // Finder, on the new file in the video's done folder
      const f = render.project === pr.id && render.path;
      if (f && fs.existsSync(f)) spawn("open", ["-R", f]); else spawn("open", [pr.exportDir]);
      return json(res, 200, { ok: true });
    }
    // remove a video from the list: its whole folder (raw, done, captions) goes to the Trash, where it can be put back
    if (p === "/api/project" && req.method === "DELETE") {
      if (render.running && render.project === pr.id) return json(res, 409, { error: "It's exporting right now" });
      const trash = path.join(os.homedir(), ".Trash", `${pr.id} (Caption Editor ${Date.now().toString(36)})`);
      stopPreview(pr); fs.renameSync(pr.dir, trash);
      return json(res, 200, { ok: true });
    }

    res.writeHead(404); res.end("not found");
  } catch (e) { json(res, 500, { error: String(e) }); }
}).listen(PORT, "127.0.0.1", () => console.log(`Caption Editor → http://localhost:${PORT}  ·  videos in ${VIDEOS}`)); // this Mac only, not the network
