.pragma library

// Pure helpers for the Dev Ports panel: parsing the scanner's JSON,
// flattening groups into rows, glyphs and ages. No QML in here so it can be
// tested with node (tests/model.test.js).

var MAX_GROUPS = 60
var MAX_SERVERS = 200

// Nerd Font glyphs by server type key. Anything unmapped falls back to the
// runtime it most likely runs on, then to a generic code glyph.
var GLYPHS = {
  vite: 0xE8D6, vitepress: 0xE8D6, next: 0xE83E, nuxt: 0xE931, remix: 0xE93E,
  astro: 0xE735, sveltekit: 0xE8B7, angular: 0xE753, gatsby: 0xE7E3, expo: 0xE90C,
  docusaurus: 0xF0708, storybook: 0xE8B3, webpack: 0xE8E3, parcel: 0xF0399,
  eleventy: 0xF0399, wrangler: 0xE792, firebase: 0xE787, convex: 0xF0399,
  "json-server": 0xF0399, node: 0xF0399, nodemon: 0xF0399, tsx: 0xE8CA, bun: 0xE76F,
  deno: 0xF0399, django: 0xE71D, flask: 0xE7DC, fastapi: 0xE7D5, uvicorn: 0xE73C,
  gunicorn: 0xE73C, streamlit: 0xE8B4, jupyter: 0xE80F, mkdocs: 0xE73C,
  "python-http": 0xE73C, python: 0xE73C, rails: 0xE604, puma: 0xE739, ruby: 0xE739,
  jekyll: 0xE739, laravel: 0xE73F, symfony: 0xF0AE6, php: 0xE73D, hugo: 0xE7FE,
  phoenix: 0xE860, spring: 0xE8AC, java: 0xE738, dotnet: 0xE77F, air: 0xE724,
  go: 0xE724, cargo: 0xE7A8, binary: 0xF018D,
  postgresql: 0xE76E, mysql: 0xE704, redis: 0xE76D, mongodb: 0xE7A4, nginx: 0xE776,
  docker: 0xE7B0
}
var FALLBACK_GLYPH = 0xF0174 // code-tags

function glyph(key) {
  var cp = GLYPHS.hasOwnProperty(key) ? GLYPHS[key] : FALLBACK_GLYPH
  return String.fromCodePoint(cp)
}

function clip(value, n) {
  var s = value === undefined || value === null ? "" : String(value)
  return s.length > n ? s.slice(0, n - 1) + "…" : s
}

function int(value) {
  var n = Number(value)
  return isFinite(n) ? Math.floor(n) : 0
}

// Only URLs the scanner builds: http(s), a local host, a numeric port.
var URL_RE = /^https?:\/\/(localhost|\d{1,3}(\.\d{1,3}){3}|\[[0-9a-fA-F:]+\]):\d{1,5}\/$/
function safeUrl(url) {
  var s = String(url || "")
  return URL_RE.test(s) ? s : ""
}

// A LAN URL for phones: http(s) on a private IPv4 address.
var LAN_RE = /^https?:\/\/(192\.168|10|172\.(1[6-9]|2\d|3[01]))(\.\d{1,3}){2,3}:\d{1,5}\/$/
function safeLanUrl(url) {
  var s = String(url || "")
  return LAN_RE.test(s) ? s : ""
}

// Absolute path without control characters, for "open folder".
function safePath(path) {
  var s = String(path || "")
  return /^\/[^\u0000-\u001f]*$/.test(s) && s.length < 1024 ? s : ""
}

function cleanServer(r) {
  if (!r || typeof r !== "object") return null
  var port = int(r.port)
  if (port < 1 || port > 65535) return null
  var extra = Array.isArray(r.extraPorts) ? r.extraPorts.slice(0, 8).map(int).filter(function(p) { return p > 0 && p < 65536 }) : []
  return {
    key: clip(r.key, 24),
    type: clip(r.type, 40),
    command: clip(r.command, 160),
    // "apps/admin" -> "admin": the app's folder within its repo.
    appName: clip(String(r.app || "").split("/").filter(function(x) { return x.length > 0 }).pop() || "", 40),
    port: port,
    pid: int(r.pid),
    start: int(r.start),
    startedAt: int(r.startedAt),
    container: /^[0-9a-f]{6,64}$/.test(String(r.container || "")) ? String(r.container) : "",
    url: safeUrl(r.url),
    lanUrl: safeLanUrl(r.lanUrl),
    network: r.exposure === "network",
    kind: r.kind === "app" ? "app" : "service",
    memKb: Math.max(0, int(r.memKb)),
    cpu: isFinite(Number(r.cpu)) && r.cpu !== null && r.cpu !== undefined ? Math.max(0, Math.min(6400, Number(r.cpu))) : -1,
    // Docker's own health check; app health comes from the panel's probe.
    dockerHealth: ["healthy", "unhealthy", "starting"].indexOf(r.health) >= 0 ? r.health : "",
    extraPorts: extra
  }
}

// Scanner JSON -> { groups: [...], count } or null when it is unusable, so
// the panel can keep showing the last good list.
function parse(text) {
  if (!text || text.length > 2 * 1024 * 1024) return null
  var doc
  try { doc = JSON.parse(text) } catch (e) { return null }
  if (!doc || !Array.isArray(doc.groups)) return null
  var groups = []
  var count = 0
  for (var i = 0; i < doc.groups.length && i < MAX_GROUPS; i++) {
    var g = doc.groups[i]
    if (!g || !Array.isArray(g.servers)) continue
    var servers = []
    for (var j = 0; j < g.servers.length && count < MAX_SERVERS; j++) {
      var s = cleanServer(g.servers[j])
      if (s) { servers.push(s); count++ }
    }
    if (servers.length === 0) continue
    var st = g.stack && typeof g.stack === "object" ? g.stack : null
    groups.push({
      pinned: g.pinned === true,
      stack: st && int(st.pid) > 1 && /^[0-9a-f]{12}$/.test(String(st.id))
        ? { pid: int(st.pid), start: int(st.start), id: String(st.id), command: clip(st.command, 160), servers: int(st.servers) }
        : null,
      name: clip(g.name, 60),
      display: clip(g.display, 120),
      path: safePath(g.path),
      branch: clip(g.branch, 40),
      docker: g.kind === "docker",
      servers: servers
    })
  }
  var recent = []
  var rs = Array.isArray(doc.recent) ? doc.recent : []
  for (var k = 0; k < rs.length && recent.length < 5; k++) {
    var e = rs[k]
    if (!e || !/^[0-9a-f]{12}$/.test(String(e.id))) continue
    // The exact command Restart will run: shown whole in the confirmation,
    // so an entry too long to show is left out rather than shortened.
    var command = e.command === undefined || e.command === null ? "" : String(e.command)
    var folder = e.folder === undefined || e.folder === null ? "" : String(e.folder)
    if (command === "" || command.length > 8192 || folder === "" || folder.length > 1024) continue
    recent.push({
      id: String(e.id), name: clip(e.name, 60), branch: clip(e.branch, 40),
      command: command, folder: folder, stoppedAt: int(e.stoppedAt),
      apps: Array.isArray(e.apps) ? e.apps.slice(0, 12).map(function(a) { return clip(a, 30) }) : []
    })
  }
  return { groups: groups, count: count, recent: recent }
}

// Per group: apps (rows with a page to open) and services (chips).
function split(group) {
  var apps = [], services = []
  for (var i = 0; i < group.servers.length; i++)
    (group.servers[i].kind === "app" ? apps : services).push(group.servers[i])
  return { apps: apps, services: services }
}

// When a group's processes all started within a minute of each other (one
// stack), its uptime is shown once on the header instead of on every row.
function sharedStart(group) {
  var lo = Infinity, hi = 0, n = 0
  for (var i = 0; i < group.servers.length; i++) {
    var s = group.servers[i]
    if (s.container || !s.startedAt) continue
    lo = Math.min(lo, s.startedAt); hi = Math.max(hi, s.startedAt); n++
  }
  return n >= 2 && hi - lo <= 60 ? lo : 0
}

// "chat", "vite", "5314": filter text matches app, type, port, repo, branch.
function matches(server, group, query) {
  var q = String(query || "").toLowerCase().trim()
  if (q === "") return true
  var hay = [server.appName, server.type, String(server.port), server.command, group.name, group.branch].join(" ").toLowerCase()
  return q.split(/\s+/).every(function(w) { return hay.indexOf(w) >= 0 })
}

function filterGroups(groups, query) {
  if (String(query || "").trim() === "") return groups
  var out = []
  for (var i = 0; i < groups.length; i++) {
    var g = groups[i], keep = []
    for (var j = 0; j < g.servers.length; j++) if (matches(g.servers[j], g, query)) keep.push(g.servers[j])
    if (keep.length > 0) out.push(Object.assign({}, g, { servers: keep }))
  }
  return out
}

function memText(kb) {
  if (!kb) return ""
  return kb >= 1048576 ? (kb / 1048576).toFixed(1) + " GB" : Math.round(kb / 1024) + " MB"
}

// Fields that change on every scan. They are kept out of the list the
// panel's rows are built from, so a scan that only moved memory or CPU
// updates text in place instead of rebuilding every row (which replayed
// their entrance and dropped the hover under the pointer).
var LIVE_FIELDS = ["memKb", "cpu", "dockerHealth"]

function liveMap(groups) {
  var out = {}
  for (var i = 0; i < groups.length; i++)
    for (var j = 0; j < groups[i].servers.length; j++) {
      var s = groups[i].servers[j], v = {}
      for (var k = 0; k < LIVE_FIELDS.length; k++) v[LIVE_FIELDS[k]] = s[LIVE_FIELDS[k]]
      out[serverId(s)] = v
    }
  return out
}

// Everything else: when this is unchanged, the rows can stay as they are.
function structureKey(groups) {
  return JSON.stringify(groups, function(key, value) {
    return LIVE_FIELDS.indexOf(key) >= 0 || key === "index" || key === "groupIndex" ? undefined : value
  })
}

// The dialog wraps only between words: add zero-width break points after
// path separators and inside very long tokens, so a long command is shown
// whole instead of clipped. The visible text is unchanged.
function breakable(text) {
  return String(text).replace(/([\/=,:])/g, "$1\u200B").replace(/([^\s\u200B]{28})(?=[^\s\u200B])/g, "$1\u200B")
}

// Escape for notification bodies, which daemons may read as markup.
function escapeMarkup(text) {
  return String(text || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
}

// Flat list the keyboard cursor walks: app rows only (services are chips),
// in display order.
// Each server also learns its own position (index) and its group's
// (groupIndex): QML hands delegates copies of these objects, so looking
// them up by identity with indexOf() never finds them.
function flatten(groups) {
  var out = []
  for (var i = 0; i < groups.length; i++)
    for (var j = 0; j < groups[i].servers.length; j++) {
      var s = groups[i].servers[j]
      s.groupIndex = i
      if (s.kind !== "app") { s.index = -1; continue }
      s.index = out.length
      out.push(s)
    }
  return out
}

function serverId(s) {
  return s.container ? "c:" + s.container + ":" + s.port : s.pid + ":" + s.port
}

function clampIndex(i, n) {
  if (n <= 0) return -1
  return Math.max(0, Math.min(n - 1, i))
}

// { key, n } for an uptime label; the QML side translates it.
function uptime(startedAt, nowSec) {
  if (!startedAt) return { key: "", n: 0 }
  var s = Math.max(0, nowSec - startedAt)
  if (s < 60) return { key: "up.now", n: 0 }
  if (s < 3600) return { key: "up.minutes", n: Math.floor(s / 60) }
  if (s < 86400) return { key: "up.hours", n: Math.floor(s / 3600) }
  return { key: "up.days", n: Math.floor(s / 86400) }
}

// The short form of a command line for the row's second line: drop the
// interpreter and long paths, keep what a person would recognize.
function shortCommand(command) {
  var parts = String(command || "").split(/\s+/).filter(function(p) { return p.length > 0 })
  if (parts.length === 0) return ""
  var shown = parts.map(function(p) { return p.indexOf("/") >= 0 && p.charAt(0) !== "-" ? p.split("/").pop() || p : p })
  if (shown.length > 1 && /^(node|python[\d.]*|ruby|php|bun|deno)$/.test(shown[0])) {
    shown.shift()
    if (shown.length > 1 && shown[0] === "-m") shown.shift()
  }
  return clip(shown.join(" "), 80)
}

if (typeof module !== "undefined") module.exports = {
  glyph: glyph, parse: parse, flatten: flatten, serverId: serverId, clampIndex: clampIndex,
  uptime: uptime, shortCommand: shortCommand, safeUrl: safeUrl, safePath: safePath, GLYPHS: GLYPHS,
  safeLanUrl: safeLanUrl, split: split, sharedStart: sharedStart, matches: matches,
  filterGroups: filterGroups, memText: memText, escapeMarkup: escapeMarkup,
  liveMap: liveMap, structureKey: structureKey, breakable: breakable
}
