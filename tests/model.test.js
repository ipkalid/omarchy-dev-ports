// Run: node tests/model.test.js
const fs = require("fs"), path = require("path"), assert = require("assert")
const src = fs.readFileSync(path.join(__dirname, "..", "Model.js"), "utf8").replace(/^\.pragma library\s*/, "")
const module_ = { exports: {} }
new Function("module", src)(module_)
const M = module_.exports
let n = 0
const test = (name, fn) => { fn(); n++; console.log("ok -", name) }

const doc = (servers, extra) => JSON.stringify({ groups: [Object.assign({ name: "web", display: "~/web", path: "/home/u/web", branch: "main", servers }, extra)] })
const srv = (o) => Object.assign({ key: "vite", type: "Vite", command: "node /p/node_modules/.bin/vite", port: 5173, pid: 10, start: 5, startedAt: 100, container: "", url: "http://localhost:5173/", exposure: "local" }, o)

test("parses a scan", () => {
  const r = M.parse(doc([srv()]))
  assert.equal(r.count, 1)
  assert.equal(r.groups[0].servers[0].port, 5173)
})
test("rejects garbage and keeps nothing", () => {
  assert.equal(M.parse("not json"), null)
  assert.equal(M.parse(JSON.stringify({})), null)
})
test("drops out-of-range ports and empty groups", () => {
  const r = M.parse(doc([srv({ port: 0 }), srv({ port: 70000 })]))
  assert.equal(r.count, 0)
  assert.equal(r.groups.length, 0)
})
test("only local http(s) URLs survive", () => {
  assert.equal(M.safeUrl("http://localhost:3000/"), "http://localhost:3000/")
  assert.equal(M.safeUrl("https://127.0.0.1:8443/"), "https://127.0.0.1:8443/")
  assert.equal(M.safeUrl("javascript:alert(1)"), "")
  assert.equal(M.safeUrl("http://evil.example:80/"), "")
  assert.equal(M.safeUrl("file:///etc/passwd"), "")
  assert.equal(M.parse(doc([srv({ url: "http://x.example:1/" })])).groups[0].servers[0].url, "")
})
test("folder paths must be absolute without control characters", () => {
  assert.equal(M.safePath("/home/u/web"), "/home/u/web")
  assert.equal(M.safePath("relative"), "")
  assert.equal(M.safePath("/a\nb"), "")
})
test("markup-shaped text stays as data", () => {
  const evil = '<img src="https://example.invalid/t">'
  const r = M.parse(doc([srv({ command: evil, type: evil })], { name: evil, branch: evil }))
  assert.equal(r.groups[0].name, evil.slice(0, 60))
  assert.ok(r.groups[0].servers[0].command.includes("<img"))
})
test("long strings are clipped", () => {
  const r = M.parse(doc([srv({ command: "x".repeat(5000) })]))
  assert.ok(r.groups[0].servers[0].command.length <= 160)
})
test("container ids are validated", () => {
  assert.equal(M.parse(doc([srv({ container: "abc123def456" })])).groups[0].servers[0].container, "abc123def456")
  assert.equal(M.parse(doc([srv({ container: "; rm -rf" })])).groups[0].servers[0].container, "")
})
test("unknown type keys fall back to a glyph", () => {
  assert.equal(M.glyph("nope"), String.fromCodePoint(0xF0174))
  assert.equal(M.glyph("vite"), String.fromCodePoint(0xE8D6))
})
test("flatten keeps display order", () => {
  const g = [{ servers: [{ port: 1, kind: "app" }, { port: 2, kind: "app" }] }, { servers: [{ port: 3, kind: "app" }] }]
  assert.deepEqual(M.flatten(g).map(s => s.port), [1, 2, 3])
  // Positions travel with the data, so copies made by QML still know them.
  const copies = JSON.parse(JSON.stringify(g))
  assert.deepEqual(copies[0].servers.map(s => s.index), [0, 1])
  assert.deepEqual(copies[1].servers.map(s => [s.index, s.groupIndex]), [[2, 1]])
})
test("uptime buckets", () => {
  assert.deepEqual(M.uptime(100, 130), { key: "up.now", n: 0 })
  assert.deepEqual(M.uptime(100, 100 + 600), { key: "up.minutes", n: 10 })
  assert.deepEqual(M.uptime(100, 100 + 7200), { key: "up.hours", n: 2 })
  assert.deepEqual(M.uptime(0, 5), { key: "", n: 0 })
})
test("short command drops interpreter and paths", () => {
  assert.equal(M.shortCommand("node /home/u/p/node_modules/.bin/vite --port 5173"), "vite --port 5173")
  assert.equal(M.shortCommand("npm run dev"), "npm run dev")
  assert.equal(M.shortCommand("python3 -m http.server 8000"), "http.server 8000")
  assert.equal(M.shortCommand("/usr/bin/python3 manage.py runserver"), "manage.py runserver")
})
test("docker groups are marked and have no folder", () => {
  const r = M.parse(JSON.stringify({ groups: [{ name: "Docker", display: "docker run", path: "", kind: "docker", servers: [srv({ pid: 0, container: "90828f790e6f" })] }] }))
  assert.equal(r.groups[0].docker, true)
  assert.equal(r.groups[0].path, "")
  assert.equal(M.serverId(r.groups[0].servers[0]), "c:90828f790e6f:5173")
})
test("monorepo apps are named by their folder", () => {
  assert.equal(M.parse(doc([srv({ app: "apps/admin" })])).groups[0].servers[0].appName, "admin")
  assert.equal(M.parse(doc([srv()])).groups[0].servers[0].appName, "")
})
test("apps and services split; flatten indexes apps only", () => {
  const r = M.parse(doc([srv({ kind: "app" }), srv({ kind: "service", port: 5432, url: "" })]))
  const parts = M.split(r.groups[0])
  assert.equal(parts.apps.length, 1); assert.equal(parts.services.length, 1)
  const f = M.flatten(r.groups)
  assert.equal(f.length, 1); assert.equal(parts.services[0].index, -1)
})
test("shared start when a stack started together", () => {
  const g = { servers: [{ startedAt: 100 }, { startedAt: 130 }] }
  assert.equal(M.sharedStart(g), 100)
  assert.equal(M.sharedStart({ servers: [{ startedAt: 100 }, { startedAt: 900 }] }), 0)
})
test("filter matches app, port and repo", () => {
  const r = M.parse(doc([srv({ app: "apps/chat", port: 5314 }), srv({ app: "apps/admin", port: 5315 })]))
  assert.equal(M.filterGroups(r.groups, "chat")[0].servers.length, 1)
  assert.equal(M.filterGroups(r.groups, "5315")[0].servers[0].appName, "admin")
  assert.equal(M.filterGroups(r.groups, "web").length, 1)
  assert.equal(M.filterGroups(r.groups, "nope").length, 0)
})
test("LAN urls must be private addresses", () => {
  assert.equal(M.safeLanUrl("http://192.168.1.20:5173/"), "http://192.168.1.20:5173/")
  assert.equal(M.safeLanUrl("http://8.8.8.8:80/"), "")
  assert.equal(M.safeLanUrl("javascript:1"), "")
})
test("stack and recent entries are validated", () => {
  const r = M.parse(JSON.stringify({ groups: [{ name: "x", path: "/h/x", stack: { pid: 1, id: "bad" }, servers: [srv()] }],
    recent: [{ id: "707de8bfca01", name: "<b>x</b>", command: "bun run stack", folder: "/h/x", stoppedAt: 5, apps: ["a"] }, { id: "nope" }] }))
  assert.equal(r.groups[0].stack, null)
  assert.equal(r.recent.length, 1); assert.equal(r.recent[0].name, "<b>x</b>")
})
test("notification text is escaped", () => {
  assert.equal(M.escapeMarkup('<img src="x">&'), '&lt;img src="x"&gt;&amp;')
})
test("memory text", () => {
  assert.equal(M.memText(0), ""); assert.equal(M.memText(204800), "200 MB"); assert.equal(M.memText(2097152), "2.0 GB")
})
test("memory/CPU changes keep the row structure; new servers change it", () => {
  const a = M.parse(doc([srv({ memKb: 100, cpu: 1 })])).groups
  const b = M.parse(doc([srv({ memKb: 999, cpu: 50 })])).groups
  const c = M.parse(doc([srv(), srv({ port: 5174, pid: 11 })])).groups
  M.flatten(a); M.flatten(b)
  assert.equal(M.structureKey(a), M.structureKey(b))
  assert.notEqual(M.structureKey(a), M.structureKey(c))
  assert.equal(M.liveMap(b)["10:5173"].memKb, 999)
})
test("restart commands reach the dialog whole, with break points only", () => {
  const long = "/home/u/.bun/bin/bun run stack start " + "x".repeat(300)
  const d = M.parse(JSON.stringify({ groups: [], recent: [{ id: "abcdefabcdef", name: "p", command: long, folder: "/h/p/apps/web", stoppedAt: 1 }] }))
  assert.equal(d.recent[0].command, long)
  assert.equal(d.recent[0].folder, "/h/p/apps/web")
  assert.equal(M.breakable(long).replace(/\u200B/g, ""), long)
  assert.ok(M.breakable(long).split(/[\s\u200B]/).every(w => w.length <= 28))
  const tooLong = M.parse(JSON.stringify({ groups: [], recent: [{ id: "abcdefabcdef", name: "p", command: "y".repeat(9000), folder: "/h/p", stoppedAt: 1 }] }))
  assert.equal(M.parse(JSON.stringify({ groups: [], recent: [{ id: "abcdefabcdef", name: "p", command: "x", stoppedAt: 1 }] })).recent.length, 0)
  assert.equal(tooLong.recent.length, 0)
})
console.log(`${n} tests passed`)
