import QtQuick
import QtQuick.Controls
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// Dev Ports: the dev servers running on this machine, grouped by repository.
//
// bin/devports.py does the looking (ss + /proc + docker, read-only) and the
// few things that act (stop, focus, restart); this file shows the result.
// Each group is one repo or stack: apps you open in a browser are rows with
// a live health dot, databases and containers are compact chips under them.
Panel {
  id: root
  moduleName: "ipkalid.devports"
  ipcTarget: "ipkalid.devports"
  manageIpc: false

  // --- settings ------------------------------------------------------------

  readonly property int refreshSec: Math.max(2, Math.min(120, Number(setting("refreshIntervalSec", 5)) || 5))
  readonly property bool showServerType: setting("showServerType", true) !== false
  readonly property bool showCount: setting("showCount", false) === true
  readonly property bool includeDocker: setting("includeDocker", true) !== false
  readonly property bool hideWhenEmpty: setting("hideWhenEmpty", true) !== false
  readonly property bool confirmStop: setting("confirmStop", true) !== false
  readonly property bool healthChecks: setting("healthChecks", true) !== false
  readonly property bool notifyOnStop: setting("notifyOnStop", false) === true
  readonly property bool rememberStacks: setting("rememberStacks", true) !== false
  readonly property string density: String(setting("density", "Auto"))
  readonly property string ignoredPorts: String(setting("ignoredPorts", "")).replace(/[^0-9,]/g, "").slice(0, 400)

  readonly property bool compact: density === "Compact" || (density === "Auto" && root.flat.length > 8)

  readonly property var glyphs: ({
    bar: String.fromCodePoint(0xF0174),      // code-tags
    folder: String.fromCodePoint(0xF0256),   // folder-outline
    branch: String.fromCodePoint(0xF062C),   // source-branch
    open: String.fromCodePoint(0xF03CC),     // open-in-new
    copy: String.fromCodePoint(0xF018F),     // content-copy
    stop: String.fromCodePoint(0xF04DB),     // stop
    phone: String.fromCodePoint(0xF011C),    // cellphone
    terminal: String.fromCodePoint(0xF018D), // console
    pin: String.fromCodePoint(0xF0403),      // pin
    pinOff: String.fromCodePoint(0xF0404),   // pin-off
    search: String.fromCodePoint(0xF0349),   // magnify
    restart: String.fromCodePoint(0xF0709),  // restart
    history: String.fromCodePoint(0xF02DA)   // history
  })

  readonly property color ink: root.bar ? root.bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(ink, 1.4)
  readonly property color accent: Commons.Color.accent
  readonly property string fontFamily: root.bar ? root.bar.fontFamily : Style.font.family

  // Status colours come from the theme's palette, which the shell's colour
  // object doesn't expose; fall back to calm defaults.
  property color good: "#7fb069"
  property color warn: "#d9a441"
  property color bad: Commons.Color.urgent
  FileView {
    id: themeColors
    path: Commons.Color.currentThemePath + "/colors.toml"
    watchChanges: true
    printErrors: false
    onFileChanged: reload()
    onLoaded: {
      var text = String(themeColors.text()).slice(0, 20000)
      function hex(key) {
        var m = text.match(new RegExp("^\\s*" + key + "\\s*=\\s*\"(#[0-9a-fA-F]{6})\"", "m"))
        return m ? m[1] : ""
      }
      if (hex("green")) root.good = hex("green")
      if (hex("yellow")) root.warn = hex("yellow")
      if (hex("red")) root.bad = hex("red")
    }
  }

  // --- state ---------------------------------------------------------------

  property var groups: []          // everything from the last scan
  property var live: ({})          // serverId -> { memKb, cpu, dockerHealth }
  property string structKey: ""
  function liveOf(server) { return root.live[Model.serverId(server)] || server }
  property var visibleGroups: []   // after the filter
  property var flat: []            // visible app rows, cursor order
  property var recent: []
  property int totalApps: 0
  property int totalServices: 0
  property int totalContainers: 0
  readonly property int count: totalApps + totalServices + totalContainers

  property int cursor: -1
  property bool cursorActive: false
  property real nowSec: Date.now() / 1000
  property string notice: ""
  property var pending: null       // { action, subject } awaiting confirm
  property var health: ({})        // url -> up | error | down
  property string query: ""
  property bool filtering: false
  property var qrFor: null         // server whose phone QR is showing
  property string qrPath: ""
  property int qrNonce: 0

  // Server ids seen in the last scan with a label, and the ones we stopped
  // ourselves, so a server that vanishes on its own can be announced.
  property var lastSeen: ({})
  property var expectedGone: ({})
  property bool firstScan: true

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }
  function t(key) { return strings.t(key) }
  function num(n) { return Commons.I18n.formatNumber(n) }

  function uptimeText(startedAt) {
    var u = Model.uptime(startedAt, root.nowSec)
    if (u.key === "") return ""
    return u.key === "up.now" ? t(u.key) : strings.tn(u.key, u.n).arg(num(u.n))
  }

  function agoText(at) {
    var u = Model.uptime(at, root.nowSec)
    if (u.key === "") return ""
    return u.key === "up.now" ? t("ago.now") : strings.tn(u.key.replace("up.", "ago."), u.n).arg(num(u.n))
  }

  // Monorepo apps are named by their folder (admin, api, chat); the
  // framework moves to the second line. Otherwise the framework is the title.
  function title(server) {
    if (server.appName !== "") return server.appName
    return root.showServerType ? server.type : Model.shortCommand(server.command).split(" ")[0] || server.type
  }

  // Chips name a service by its Compose service or container name when the
  // scanner put one first ("auth-postgres · postgres:17"), else its type.
  function chipName(server) {
    var c = String(server.command)
    return c.indexOf(" · ") > 0 ? c.split(" · ")[0] : server.type
  }

  function metaFor(server, group) {
    var parts = []
    if (server.appName !== "" && root.showServerType) parts.push(server.type)
    else {
      var cmd = Model.shortCommand(server.command)
      if (cmd) parts.push(cmd)
    }
    if (!group || Model.sharedStart(group) === 0) {
      var up = uptimeText(server.startedAt)
      if (up) parts.push(up)
    }
    var live = root.liveOf(server)
    var mem = Model.memText(live.memKb)
    if (mem) parts.push(mem)
    if (live.cpu >= 15) parts.push(t("row.cpu").arg(num(Math.round(live.cpu))))
    return parts.join("  ·  ")
  }

  function healthOf(server) {
    var dh = root.liveOf(server).dockerHealth
    if (dh === "healthy") return "up"
    if (dh === "unhealthy") return "error"
    if (dh === "starting") return "starting"
    return server.url !== "" && root.health[server.url] ? root.health[server.url] : ""
  }

  function healthColor(h) {
    return h === "up" ? root.good : h === "down" ? root.bad : h === "" ? "transparent" : root.warn
  }

  function healthLabel(h) {
    return h === "" ? "" : t("health." + h)
  }

  function summary() {
    if (root.count === 0) return t("panel.none")
    var parts = []
    if (root.totalApps > 0) parts.push(strings.tn("panel.apps", root.totalApps).arg(num(root.totalApps)))
    if (root.totalServices > 0) parts.push(strings.tn("panel.services", root.totalServices).arg(num(root.totalServices)))
    if (root.totalContainers > 0) parts.push(strings.tn("panel.containers", root.totalContainers).arg(num(root.totalContainers)))
    return parts.join("  ·  ")
  }

  // --- scanning ------------------------------------------------------------

  readonly property string helper: Qt.resolvedUrl("bin/devports.py").toString().replace(/^file:\/\//, "")
  function helperCmd(args) { return ["/usr/bin/python3", "-I", root.helper].concat(args) }
  property bool scanAgain: false

  function refresh() {
    if (scanner.running) { scanAgain = true; return }
    var cmd = helperCmd(["scan"])
    if (root.includeDocker) cmd.push("--docker")
    scanner.command = cmd
    scanner.environment = { "DEVPORTS_IGNORE": root.ignoredPorts, "DEVPORTS_HISTORY": root.rememberStacks ? "1" : "0" }
    scanner.running = true
    scanDeadline.restart()
  }

  // Rebuild the filtered view. Flatten before assigning: it stamps each
  // server's index, which QML's copies of the objects must carry.
  function rebuild() {
    var keep = root.cursorActive && root.cursor >= 0 && root.cursor < root.flat.length
      ? Model.serverId(root.flat[root.cursor]) : ""
    var vis = Model.filterGroups(root.groups, root.query)
    var flat = Model.flatten(vis)
    root.flat = flat
    root.visibleGroups = vis
    var idx = -1
    if (keep !== "")
      for (var i = 0; i < flat.length; i++) if (Model.serverId(flat[i]) === keep) { idx = i; break }
    root.cursor = idx >= 0 ? idx : Model.clampIndex(root.cursor < 0 ? 0 : root.cursor, flat.length)
  }

  function applyScan(text) {
    scanDeadline.stop()
    var parsed = Model.parse(text)
    if (!parsed) return   // keep the last good list
    root.nowSec = Date.now() / 1000
    var apps = 0, services = 0, containers = 0
    var seen = {}
    for (var i = 0; i < parsed.groups.length; i++) {
      var g = parsed.groups[i]
      for (var j = 0; j < g.servers.length; j++) {
        var s = g.servers[j]
        if (s.kind === "app") apps++
        else if (s.container) containers++
        else services++
        seen[Model.serverId(s)] = { label: (s.appName || s.type) + " :" + s.port, group: g.name }
      }
    }
    announceGone(seen)
    root.totalApps = apps
    root.totalServices = services
    root.totalContainers = containers
    root.live = Model.liveMap(parsed.groups)
    // Same servers as last time: leave the rows alone, only live values move.
    var key = Model.structureKey(parsed.groups)
    if (key !== root.structKey) {
      root.structKey = key
      root.groups = parsed.groups
      root.rebuild()
    }
    if (JSON.stringify(parsed.recent) !== JSON.stringify(root.recent)) root.recent = parsed.recent
  }

  // A server that disappears without being stopped from here: crashed,
  // killed in its terminal, or its stack exited. Opt-in.
  function announceGone(seen) {
    if (root.notifyOnStop && !root.firstScan) {
      for (var id in root.lastSeen) {
        if (seen[id] || root.expectedGone[id]) continue
        var was = root.lastSeen[id]
        Quickshell.execDetached(["/usr/bin/notify-send", "--app-name=Dev Ports", "--icon=dialog-warning",
          root.t("notify.title").arg(Model.escapeMarkup(was.label)),
          root.t("notify.body").arg(Model.escapeMarkup(was.group))])
      }
    }
    root.firstScan = false
    root.lastSeen = seen
    var still = {}
    for (var k in root.expectedGone) if (seen[k]) still[k] = true
    root.expectedGone = still
  }

  Process {
    id: scanner
    stdout: StdioCollector {
      id: scanOut
      waitForEnd: true
      onStreamFinished: root.applyScan(scanOut.text)
    }
    onExited: if (root.scanAgain) { root.scanAgain = false; Qt.callLater(root.refresh) }
  }

  Timer {
    id: scanDeadline
    interval: 8000
    onTriggered: scanner.running = false
  }

  // Faster while the panel is open so a server you just started shows up.
  Timer {
    interval: root.opened ? 2000 : root.refreshSec * 1000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  // Health: ask each app for its page while the panel is open.
  function checkHealth() {
    if (prober.running) return
    var urls = []
    for (var i = 0; i < root.flat.length; i++) if (root.flat[i].url !== "") urls.push(root.flat[i].url)
    if (urls.length === 0) return
    prober.command = helperCmd(["health"].concat(urls.slice(0, 40)))
    prober.running = true
    probeDeadline.restart()
  }

  // The helper has its own 4 s deadline; if it still hasn't exited, stop it
  // so the next probe can run.
  Timer { id: probeDeadline; interval: 7000; onTriggered: if (prober.running) prober.running = false }

  Process {
    id: prober
    onExited: probeDeadline.stop()
    stdout: StdioCollector {
      id: probeOut
      waitForEnd: true
      onStreamFinished: {
        var text = probeOut.text
        if (!text || text.length > 65536) return
        try {
          var m = JSON.parse(text)
          var clean = {}
          for (var url in m) if (["up", "error", "down"].indexOf(m[url]) >= 0 && Model.safeUrl(url) !== "") clean[url] = m[url]
          root.health = clean
        } catch (e) {}
      }
    }
  }

  // Health on its own slower clock, so dev servers don't log a request
  // every scan. First probe right after opening.
  Timer {
    interval: 10000
    repeat: true
    running: root.opened && root.healthChecks
    onTriggered: root.checkHealth()
  }
  Timer { id: firstProbe; interval: 600; onTriggered: if (root.healthChecks) root.checkHealth() }

  Timer { id: settle; interval: 900; onTriggered: root.refresh() }
  Timer { id: noticeTimer; interval: 2600; onTriggered: root.notice = "" }
  Timer { interval: 30000; repeat: true; running: root.opened; onTriggered: root.nowSec = Date.now() / 1000 }

  // --- actions -------------------------------------------------------------

  function say(text) { root.notice = text; noticeTimer.restart() }

  function openServer(server) {
    if (!server) return
    var url = Model.safeUrl(server.url)
    if (url === "") { say(t("notice.notWeb")); return }
    Quickshell.execDetached(["/usr/bin/xdg-open", url])
    root.close()
  }

  function openAll(group) {
    if (!group) return
    var n = 0
    for (var i = 0; i < group.servers.length; i++) {
      var url = group.servers[i].kind === "app" ? Model.safeUrl(group.servers[i].url) : ""
      if (url !== "" && n < 12) { Quickshell.execDetached(["/usr/bin/xdg-open", url]); n++ }
    }
    if (n > 0) root.close()
  }

  function copyText(text) {
    Quickshell.execDetached(["/usr/bin/wl-copy", "--", text])
    say(t("notice.copied").arg(text))
  }

  function copyServer(server) {
    if (!server) return
    copyText(Model.safeUrl(server.url) || ("localhost:" + server.port))
  }

  function openFolder(group) {
    var path = group ? Model.safePath(group.path) : ""
    if (path === "") return
    Quickshell.execDetached(["/usr/bin/xdg-open", path])
    root.close()
  }

  function focusTerminal(server) {
    if (!server || !server.pid) { say(t("notice.noWindow")); return }
    Quickshell.execDetached(helperCmd(["focus", String(server.pid), String(server.start)]))
    root.close()
  }

  function togglePin(group) {
    var path = group ? Model.safePath(group.path) : ""
    if (path === "") return
    pinner.command = helperCmd(["pin", path])
    pinner.running = true
  }
  Process { id: pinner; onExited: root.refresh() }

  function showQr(server) {
    if (!server || server.lanUrl === "") { say(t("notice.notLan")); return }
    root.qrFor = server
    root.qrPath = ""
    qrMaker.command = helperCmd(["qr", server.lanUrl])
    qrMaker.running = true
  }
  Process {
    id: qrMaker
    stdout: StdioCollector {
      id: qrOut
      waitForEnd: true
      onStreamFinished: {
        try {
          var r = JSON.parse(qrOut.text)
          if (r.ok && /^\/run\/user\/\d+\/ipkalid-devports-qr\.png$/.test(String(r.path))) {
            root.qrPath = String(r.path)
            root.qrNonce++
            return
          }
        } catch (e) {}
        // No qrencode (or it failed): say so instead of a blank square.
        root.qrFor = null
        root.say(root.t("notice.noQr"))
      }
    }
  }

  function groupOf(server) {
    if (!server || server.groupIndex === undefined) return null
    return server.groupIndex >= 0 && server.groupIndex < root.visibleGroups.length ? root.visibleGroups[server.groupIndex] : null
  }

  function ask(action, subject) {
    if (!subject) return
    if (action === "stop" && !root.confirmStop) { root.perform(action, subject); return }
    root.pending = { action: action, subject: subject }
    confirmLoader.active = true
  }

  function confirmMessage() {
    var p = root.pending
    if (!p) return ""
    if (p.action === "stop") return t("confirm.stop").arg((p.subject.appName || p.subject.type) + " :" + p.subject.port)
    if (p.action === "stopStack")
      return strings.tn("confirm.stopStack", p.subject.stack.servers).arg(num(p.subject.stack.servers)).arg(p.subject.name)
        + "\n" + p.subject.stack.command
    if (p.action === "restart") return t("confirm.restart") + "\n\n" + Model.breakable(p.subject.command) + "\n\n" + t("confirm.restartIn").arg(Model.breakable(p.subject.folder))
    return ""
  }

  function confirmLabel() {
    var p = root.pending
    return p && p.action === "restart" ? t("action.restart") : t("action.stop")
  }

  function perform(action, subject) {
    if (!subject) return
    if (action === "stop") {
      var cmd = subject.container
        ? helperCmd(["stop-container", subject.container])
        : helperCmd(["stop", String(subject.pid), String(subject.start)])
      var gone = Object.assign({}, root.expectedGone)
      gone[Model.serverId(subject)] = true
      root.expectedGone = gone
      Quickshell.execDetached(cmd)
      say(t("notice.stopped").arg(":" + subject.port))
    } else if (action === "stopStack" && subject.stack) {
      var all = Object.assign({}, root.expectedGone)
      for (var i = 0; i < subject.servers.length; i++) all[Model.serverId(subject.servers[i])] = true
      root.expectedGone = all
      Quickshell.execDetached(helperCmd(["stop-tree", String(subject.stack.pid), String(subject.stack.start)]))
      say(t("notice.stoppedStack").arg(subject.name))
    } else if (action === "restart") {
      Quickshell.execDetached(helperCmd(["restart", subject.id]))
      say(t("notice.restarting").arg(subject.name))
    }
    settle.restart()
  }

  function cursorServer() {
    return root.cursor >= 0 && root.cursor < root.flat.length ? root.flat[root.cursor] : null
  }

  function moveCursor(dy) {
    if (root.flat.length === 0) return
    if (!root.cursorActive) { root.cursorActive = true; root.cursor = 0; return }
    root.cursor = Model.clampIndex(root.cursor + dy, root.flat.length)
  }

  function revealRow(item) {
    if (!item) return
    // The first app sits under its group header: show that too.
    if (root.cursor <= 0) { flick.contentY = 0; return }
    var pos = item.mapToItem(rows, 0, 0)
    if (pos.y < flick.contentY) flick.contentY = pos.y
    else if (pos.y + item.height > flick.contentY + flick.height) flick.contentY = pos.y + item.height - flick.height
  }

  function startFilter() {
    root.filtering = true
    Qt.callLater(function() { if (filterLoader.item) filterLoader.item.forceActiveFocus() })
  }

  function endFilter(clear) {
    if (clear) root.query = ""
    root.filtering = false
    keyCatcher.forceActiveFocus()
  }

  onQueryChanged: { root.cursor = 0; root.rebuild() }

  onOpenedChanged: {
    if (opened) {
      root.nowSec = Date.now() / 1000
      root.cursor = root.flat.length > 0 ? 0 : -1
      root.cursorActive = true
      root.notice = ""
      root.qrFor = null
      root.health = ({})
      flick.contentY = 0
      root.refresh()
      firstProbe.restart()
    } else {
      root.query = ""
      root.filtering = false
      root.qrFor = null
    }
  }

  ShellIpc {
    target: "ipkalid.devports"
    function open(): void { root.open() }
    function close(): void { root.close() }
    function toggle(): void { root.toggle() }
    function refresh(): void { root.refresh() }
    function count(): int { return root.count }
  }

  // Stays (dimmed) while a stopped stack can be restarted from the panel.
  visible: root.count > 0 || root.recent.length > 0 || !root.hideWhenEmpty || root.opened
  implicitWidth: visible ? button.implicitWidth : 0
  implicitHeight: visible ? button.implicitHeight : 0

  // --- bar button ----------------------------------------------------------

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: root.glyphs.bar
    dimmed: root.count === 0
    slotSize: Style.bar.iconSlot * (root.showCount && root.count > 0 && !vertical ? 1.15 : 1)
    tooltipText: root.count === 0 ? (root.recent.length > 0 ? root.t("bar.recent") : root.t("bar.empty"))
      : strings.tn("bar.tooltip", root.count).arg(root.num(root.count))
    onPressed: function(b) {
      if (b === Qt.RightButton) root.refresh()
      else root.toggle()
    }

    property int lastCount: 0
    Connections {
      target: root
      function onCountChanged() {
        if (root.count > button.lastCount) landed.restart()
        button.lastCount = root.count
      }
    }
    SequentialAnimation {
      id: landed
      NumberAnimation { target: button; property: "scale"; to: 0.9; duration: Style.duration(70); easing.type: Easing.OutCubic }
      NumberAnimation { target: button; property: "scale"; to: 1.0; duration: Style.duration(160); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut }
    }
  }

  Rectangle {
    id: badge
    visible: root.showCount && root.count > 0
    readonly property real iconHalf: Style.bar.iconSize / 2
    readonly property real ring: Math.max(1, Style.space(1.5))
    height: Style.space(13) + ring * 2
    width: Math.max(height, badgeText.implicitWidth + Style.space(6) + ring * 2)
    radius: height / 2
    x: Math.round(button.x + button.width / 2 + iconHalf - width / 2 + Style.space(2))
    y: Math.round(button.y + button.height / 2 - iconHalf - height / 2 + Style.space(1))
    color: root.bar ? root.bar.background : Commons.Color.background
    scale: button.scale

    Rectangle {
      anchors.fill: parent
      anchors.margins: badge.ring
      radius: height / 2
      color: root.accent
      Text {
        id: badgeText
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: root.count > 99 ? "99+" : root.num(root.count)
        color: root.bar ? root.bar.background : Commons.Color.background
        font.family: root.fontFamily
        font.pixelSize: Style.space(9)
        font.bold: true
      }
    }
  }

  // --- popover -------------------------------------------------------------

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: keyCatcher
    contentWidth: panel.fittedContentWidth(Style.space(460))
    contentHeight: panel.fittedContentHeight(layout.implicitHeight, Style.space(700))

    PanelKeyCatcher {
      id: keyCatcher
      anchors.fill: parent
      implicitHeight: layout.implicitHeight
      blocked: root.filtering

      readonly property bool confirming: confirmLoader.active && confirmLoader.item && confirmLoader.item.opened

      onCloseRequested: {
        if (confirming) confirmLoader.item.opened = false
        else if (root.qrFor) root.qrFor = null
        else if (root.query !== "") root.query = ""
        else root.close()
      }
      onTabRequested: function(direction) {
        if (confirming) confirmLoader.item.selectedIndex = confirmLoader.item.selectedIndex === 0 ? 1 : 0
        else root.switchPanel(direction)
      }
      onMoveRequested: function(dx, dy) {
        if (confirming) {
          if (dx !== 0) confirmLoader.item.selectedIndex = confirmLoader.item.selectedIndex === 0 ? 1 : 0
          return
        }
        if (dy !== 0) root.moveCursor(dy)
      }
      onActivateRequested: {
        if (confirming) {
          var ok = confirmLoader.item.selectedIndex === 1
          confirmLoader.item.opened = false
          if (ok && root.pending) root.perform(root.pending.action, root.pending.subject)
          root.pending = null
          return
        }
        if (root.qrFor) { root.qrFor = null; return }
        root.openServer(root.cursorServer())
      }
      onDeleteRequested: if (!confirming) root.ask("stop", root.cursorServer())
      onTextKey: function(text) {
        if (confirming) return
        var s = root.cursorServer()
        if (text === "/") root.startFilter()
        else if (text >= "1" && text <= "9") {
          var n = Number(text) - 1
          if (n < root.flat.length) root.openServer(root.flat[n])
        }
        else if (text === "c") root.copyServer(s)
        else if (text === "t") root.focusTerminal(s)
        else if (text === "q") root.showQr(s)
        else if (text === "f") root.openFolder(root.groupOf(s))
        else if (text === "p") root.togglePin(root.groupOf(s))
        else if (text === "o") root.openAll(root.groupOf(s))
        else if (text === "S") { var g = root.groupOf(s); if (g && g.stack) root.ask("stopStack", g) }
        else if (text === "r") root.refresh()
      }

      Column {
        id: layout
        width: parent.width
        spacing: Style.space(10)

        PanelHero {
          width: parent.width
          title: root.t("panel.title")
          meta: root.summary()
          foreground: root.ink
          fontFamily: root.fontFamily
          iconComponent: Text {
            textFormat: Text.PlainText
            text: root.glyphs.bar
            color: root.ink
            font.family: root.fontFamily
            font.pixelSize: Style.font.display
          }
          trailingControl: Text {
            textFormat: Text.PlainText
            text: root.num(root.totalApps)
            color: root.ink
            font.family: root.fontFamily
            font.pixelSize: Style.font.displayLarge
            font.bold: true
          }
        }

        // Filter line: "/" opens it; it narrows by app, type, port or repo.
        Item {
          visible: root.filtering || root.query !== ""
          width: parent.width
          height: visible ? Style.space(32) : 0

          Rectangle {
            anchors.fill: parent
            radius: Style.cornerRadius
            color: Util.alpha(root.ink, 0.06)
            border.width: root.filtering ? 1 : 0
            border.color: Util.alpha(root.accent, 0.6)
          }
          Text {
            id: searchGlyph
            anchors.left: parent.left
            anchors.leftMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: root.glyphs.search
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
          }
          Loader {
            id: filterLoader
            anchors.left: searchGlyph.right
            anchors.leftMargin: Style.space(8)
            anchors.right: parent.right
            anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            active: root.filtering || root.query !== ""
            sourceComponent: TextInput {
              text: root.query
              color: root.ink
              font.family: root.fontFamily
              font.pixelSize: Style.font.body
              clip: true
              maximumLength: 60
              onTextEdited: root.query = text
              Keys.onPressed: function(event) {
                if (event.key === Qt.Key_Escape) { root.endFilter(true); event.accepted = true }
                else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                  root.endFilter(false); root.openServer(root.cursorServer()); event.accepted = true
                }
                else if (event.key === Qt.Key_Down) { root.moveCursor(1); event.accepted = true }
                else if (event.key === Qt.Key_Up) { root.moveCursor(-1); event.accepted = true }
                else if (event.key === Qt.Key_Tab) { root.endFilter(false); event.accepted = true }
              }
            }
          }
          Text {
            visible: root.query === ""
            anchors.left: filterLoader.left
            anchors.verticalCenter: parent.verticalCenter
            textFormat: Text.PlainText
            text: root.t("filter.placeholder")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
          }
        }

        PanelSeparator { width: parent.width; foreground: root.ink }

        // Empty state: says what counts, so a missing server is explicable.
        Text {
          visible: root.count === 0
          width: parent.width
          textFormat: Text.PlainText
          wrapMode: Text.WordWrap
          horizontalAlignment: Text.AlignHCenter
          topPadding: Style.space(6)
          bottomPadding: Style.space(6)
          text: root.t("panel.emptyHint")
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }

        Text {
          visible: root.count > 0 && root.visibleGroups.length === 0
          width: parent.width
          textFormat: Text.PlainText
          horizontalAlignment: Text.AlignHCenter
          text: root.t("filter.none")
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.bodySmall
        }

        Flickable {
          id: flick
          visible: root.visibleGroups.length > 0
          width: parent.width
          height: Math.min(rows.implicitHeight, Style.space(470))
          contentWidth: width
          contentHeight: rows.implicitHeight
          clip: true
          boundsBehavior: Flickable.StopAtBounds
          flickableDirection: Flickable.VerticalFlick
          interactive: contentHeight > height
          ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

          Column {
            id: rows
            width: flick.width
            spacing: Style.space(12)

            Repeater {
              model: root.visibleGroups
              delegate: GroupBlock {}
            }
          }
        }

        // Stacks that ran here in the last day and have stopped.
        Column {
          visible: root.recent.length > 0 && root.query === ""
          width: parent.width
          spacing: Style.space(2)

          PanelSeparator { width: parent.width; foreground: root.ink }
          PanelSectionHeader {
            text: root.t("recent.title")
            foreground: root.ink
            fontFamily: root.fontFamily
            leftPadding: Style.space(8)
          }
          Repeater {
            model: root.recent
            delegate: RecentRow {}
          }
        }

        PanelSeparator { width: parent.width; foreground: root.ink }

        Text {
          width: parent.width
          textFormat: Text.PlainText
          horizontalAlignment: Text.AlignHCenter
          text: root.notice !== "" ? root.notice : root.t("panel.keys")
          color: root.notice !== "" ? root.ink : root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideMiddle
        }
      }

      // Phone preview: the LAN address as a QR code to scan.
      Rectangle {
        anchors.fill: parent
        z: 9
        visible: root.qrFor !== null
        color: Commons.Color.popups.background
        radius: Style.cornerRadius

        MouseArea { anchors.fill: parent; onClicked: root.qrFor = null }

        Column {
          anchors.centerIn: parent
          width: parent.width - Style.space(32)
          spacing: Style.space(12)

          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            textFormat: Text.PlainText
            text: root.qrFor ? root.t("qr.title").arg(root.title(root.qrFor)) : ""
            color: root.ink
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            font.bold: true
          }
          Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            width: Style.space(220)
            height: width
            radius: Style.cornerRadius
            color: "#ffffff"
            Image {
              anchors.fill: parent
              anchors.margins: Style.space(6)
              fillMode: Image.PreserveAspectFit
              smooth: false
              cache: false
              source: root.qrPath !== "" ? "file://" + root.qrPath + "?n=" + root.qrNonce : ""
            }
          }
          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            textFormat: Text.PlainText
            text: root.qrFor ? root.qrFor.lanUrl : ""
            color: root.accent
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
          }
          Text {
            width: parent.width
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: root.t("qr.hint")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
          }
          Button {
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.t("action.copyLan")
            iconText: root.glyphs.copy
            fontSize: Style.font.caption
            foreground: root.ink
            fontFamily: root.fontFamily
            bordered: true
            onClicked: if (root.qrFor) root.copyText(root.qrFor.lanUrl)
          }
        }
      }

      Loader {
        id: confirmLoader
        anchors.fill: parent
        z: 10
        active: false
        onLoaded: { item.opened = true; item.selectedIndex = 0 }
        sourceComponent: ConfirmDialog {
          background: Commons.Color.popups.background
          foreground: root.ink
          selectedText: Commons.Color.accent
          fontFamily: root.fontFamily
          // ConfirmDialog renders its message as plain text.
          message: root.confirmMessage()
          confirmText: root.confirmLabel()
          cancelText: root.t("action.cancel")
          onCanceled: { opened = false; root.pending = null }
          onConfirmed: {
            opened = false
            if (root.pending) root.perform(root.pending.action, root.pending.subject)
            root.pending = null
          }
          onOpenedChanged: if (!opened) Qt.callLater(function() { confirmLoader.active = false })
        }
      }
    }
  }

  // Small icon button for group headers and rows; tooltips are translations.
  component IconAction: Button {
    foreground: root.ink
    fontFamily: root.fontFamily
  }

  // One repository or stack: header, app rows, service chips.
  component GroupBlock: Column {
    id: group
    required property var modelData
    readonly property var parts: Model.split(modelData)
    readonly property int sharedAt: Model.sharedStart(modelData)
    width: parent ? parent.width : 0
    spacing: Style.space(2)

    Item {
      id: header
      width: parent.width
      implicitHeight: Math.max(Style.space(30), headerRow.implicitHeight + Style.space(6))
      readonly property bool hasFolder: group.modelData.path !== ""

      HoverHandler { id: headHover }

      Row {
        id: headerRow
        anchors.left: parent.left
        anchors.leftMargin: Style.space(8)
        anchors.right: headActions.left
        anchors.rightMargin: Style.space(6)
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(8)

        Text {
          id: folderGlyph
          textFormat: Text.PlainText
          text: group.modelData.docker ? Model.glyph("docker") : group.modelData.pinned ? root.glyphs.pin : root.glyphs.folder
          color: root.accent
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          anchors.verticalCenter: parent.verticalCenter
        }
        Text {
          id: groupName
          textFormat: Text.PlainText
          text: group.modelData.name
          color: root.ink
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          font.bold: true
          font.underline: nameHover.hovered && header.hasFolder
          anchors.verticalCenter: parent.verticalCenter
          HoverHandler { id: nameHover; cursorShape: header.hasFolder ? Qt.PointingHandCursor : Qt.ArrowCursor }
          TapHandler { enabled: header.hasFolder; onTapped: root.openFolder(group.modelData) }
          PanelToolTip { visible: nameHover.hovered && header.hasFolder; text: root.t("group.openFolder") }
        }
        // Branch chip: what tells worktrees of one repo apart.
        Rectangle {
          id: branchChip
          visible: group.modelData.branch !== ""
          width: visible ? Math.min(branchText.implicitWidth + Style.space(14), headerRow.width * 0.6) : 0
          height: branchText.implicitHeight + Style.space(4)
          radius: height / 2
          color: Util.alpha(root.accent, 0.14)
          anchors.verticalCenter: parent.verticalCenter
          Text {
            id: branchText
            anchors.centerIn: parent
            width: Math.min(implicitWidth, parent.width - Style.space(14))
            textFormat: Text.PlainText
            text: root.glyphs.branch + " " + group.modelData.branch
            color: root.accent
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            elide: Text.ElideMiddle
          }
        }
        // No branch: the folder path is the next best identity.
        Text {
          visible: group.modelData.branch === ""
          width: visible ? Math.max(0, headerRow.width - folderGlyph.width - groupName.width - upText.width - headerRow.spacing * 3) : 0
          textFormat: Text.PlainText
          text: group.modelData.display
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          elide: Text.ElideMiddle
          anchors.verticalCenter: parent.verticalCenter
        }
        Text {
          id: upText
          visible: group.sharedAt > 0
          textFormat: Text.PlainText
          text: root.uptimeText(group.sharedAt)
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          anchors.verticalCenter: parent.verticalCenter
        }
      }

      Row {
        id: headActions
        anchors.right: parent.right
        anchors.rightMargin: Style.space(4)
        anchors.verticalCenter: parent.verticalCenter
        spacing: Style.space(1)
        opacity: headHover.hovered ? 1 : 0
        visible: opacity > 0
        Behavior on opacity { NumberAnimation { duration: Style.duration(headHover.hovered ? 140 : 90); easing.type: Easing.OutCubic } }

        IconAction {
          visible: header.hasFolder
          iconText: group.modelData.pinned ? root.glyphs.pinOff : root.glyphs.pin
          tooltipText: group.modelData.pinned ? root.t("action.unpin") : root.t("action.pin")
          onClicked: root.togglePin(group.modelData)
        }
        IconAction {
          visible: group.parts.apps.length > 1
          iconText: root.glyphs.open
          tooltipText: root.t("action.openAll")
          onClicked: root.openAll(group.modelData)
        }
        IconAction {
          visible: group.modelData.stack !== null
          iconText: root.glyphs.stop
          tooltipText: root.t("action.stopStack")
          onClicked: root.ask("stopStack", group.modelData)
        }
      }
    }

    Repeater {
      model: group.parts.apps
      delegate: ServerRow { repoGroup: group.modelData }
    }

    // Databases, containers and anything without a page: one line of chips.
    Flow {
      visible: group.parts.services.length > 0
      width: parent.width - Style.space(16)
      x: Style.space(8)
      topPadding: group.parts.apps.length > 0 ? Style.space(4) : 0
      spacing: Style.space(6)

      Repeater {
        model: group.parts.services
        delegate: ServiceChip {}
      }
    }
  }

  // One app: type glyph + health dot, name, port, LAN tag, details, actions.
  component ServerRow: Item {
    id: row
    required property var modelData
    property var repoGroup: null
    readonly property int flatIndex: modelData.index !== undefined ? modelData.index : -1
    readonly property bool current: root.cursorActive && root.cursor === flatIndex
    readonly property bool hot: hover.hovered || current
    readonly property string healthState: root.healthOf(modelData)

    width: parent ? parent.width : 0
    implicitHeight: root.compact
      ? Math.max(Style.space(36), openButton.implicitHeight + Style.space(4))
      : Math.max(Style.space(46), textCol.implicitHeight + Style.space(14))

    onCurrentChanged: if (current) root.revealRow(row)

    opacity: 0
    scale: 0.97
    Component.onCompleted: { opacity = 1; scale = 1 }
    Behavior on opacity { NumberAnimation { duration: Style.duration(180); easing.type: Easing.OutCubic } }
    Behavior on scale { NumberAnimation { duration: Style.duration(180); easing.type: Easing.Bezier; easing.bezierCurve: Style.easeOut } }

    Rectangle {
      anchors.fill: parent
      radius: Style.cornerRadius
      color: Util.alpha(root.ink, row.current ? 0.10 : (hover.hovered ? 0.06 : 0))
      Behavior on color { ColorAnimation { duration: Style.duration(120) } }
    }

    HoverHandler {
      id: hover
      cursorShape: Qt.PointingHandCursor
      onHoveredChanged: if (hovered && row.flatIndex >= 0) { root.cursorActive = true; root.cursor = row.flatIndex }
    }

    MouseArea {
      anchors.fill: parent
      acceptedButtons: Qt.LeftButton | Qt.MiddleButton
      onClicked: function(mouse) {
        if (mouse.button === Qt.MiddleButton) root.copyServer(row.modelData)
        else root.openServer(row.modelData)
      }
    }


    Rectangle {
      id: tile
      anchors.left: parent.left
      anchors.leftMargin: Style.space(8)
      anchors.verticalCenter: parent.verticalCenter
      width: root.compact ? Style.space(24) : Style.space(30)
      height: width
      radius: Style.cornerRadius
      color: Util.alpha(root.ink, 0.08)
      Text {
        anchors.centerIn: parent
        textFormat: Text.PlainText
        text: root.showServerType ? Model.glyph(row.modelData.key) : root.glyphs.bar
        color: root.ink
        font.family: root.fontFamily
        font.pixelSize: root.compact ? Style.font.body : Style.font.icon
      }
      // Health dot, cut out of the tile by a ring of panel background.
      Rectangle {
        visible: row.healthState !== ""
        width: Style.space(11)
        height: width
        radius: width / 2
        x: parent.width - width * 0.7
        y: parent.height - height * 0.7
        color: Commons.Color.popups.background
        Rectangle {
          anchors.fill: parent
          anchors.margins: Style.space(2)
          radius: width / 2
          color: root.healthColor(row.healthState)
          Behavior on color { ColorAnimation { duration: Style.duration(180) } }
        }
        HoverHandler { id: dotHover }
        PanelToolTip { visible: dotHover.hovered; text: root.healthLabel(row.healthState) }
      }
    }

    Column {
      id: textCol
      anchors.left: tile.right
      anchors.leftMargin: Style.space(10)
      anchors.right: actions.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(1)

      Row {
        width: parent.width
        spacing: Style.space(6)
        Text {
          id: typeText
          textFormat: Text.PlainText
          text: root.title(row.modelData)
          color: root.ink
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          font.bold: true
          elide: Text.ElideRight
          width: Math.min(typeMetrics.advanceWidth + 1, parent.width - portText.implicitWidth - lanChip.implicitWidth - parent.spacing * 3 - (root.compact ? compactMeta.implicitWidth : 0))
          TextMetrics { id: typeMetrics; font: typeText.font; text: typeText.text }
        }
        Text {
          id: portText
          textFormat: Text.PlainText
          text: ":" + row.modelData.port
          color: root.accent
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          // Extra listeners (Vite's HMR, a debugger): only on the port itself.
          HoverHandler { id: portHover; enabled: row.modelData.extraPorts.length > 0 }
          PanelToolTip {
            visible: portHover.hovered
            text: root.t("row.also").arg(row.modelData.extraPorts.map(function(p) { return ":" + p }).join(" "))
          }
        }
        // Reachable from the network, not just this machine.
        Rectangle {
          id: lanChip
          visible: row.modelData.network
          implicitWidth: visible ? lanLabel.implicitWidth + Style.space(10) : 0
          width: implicitWidth
          height: lanLabel.implicitHeight + Style.space(2)
          radius: height / 2
          y: (portText.height - height) / 2
          color: Util.alpha(root.warn, 0.16)
          Text {
            id: lanLabel
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: root.t("row.lan")
            color: root.warn
            font.family: root.fontFamily
            font.pixelSize: Style.font.caption
            font.bold: true
          }
          HoverHandler { id: lanHover }
          PanelToolTip { visible: lanHover.hovered; text: root.t("row.network") }
        }
        Text {
          id: compactMeta
          visible: root.compact
          textFormat: Text.PlainText
          text: row.modelData.appName !== "" && root.showServerType ? row.modelData.type : ""
          color: root.dim
          font.family: root.fontFamily
          font.pixelSize: Style.font.caption
          y: (portText.height - height) / 2
        }
      }

      Text {
        visible: !root.compact
        width: parent.width
        // Command lines come from processes: never rich text.
        textFormat: Text.PlainText
        text: root.metaFor(row.modelData, row.repoGroup)
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }

    Row {
      id: actions
      anchors.right: parent.right
      anchors.rightMargin: Style.space(4)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(1)

      Row {
        spacing: Style.space(1)
        opacity: row.hot ? 1 : 0
        visible: opacity > 0
        anchors.verticalCenter: parent.verticalCenter
        Behavior on opacity { NumberAnimation { duration: Style.duration(row.hot ? 140 : 90); easing.type: Easing.OutCubic } }

        IconAction {
          iconText: root.glyphs.terminal
          tooltipText: root.t("action.terminal")
          onClicked: root.focusTerminal(row.modelData)
        }
        IconAction {
          visible: row.modelData.lanUrl !== ""
          iconText: root.glyphs.phone
          tooltipText: root.t("action.phone")
          onClicked: root.showQr(row.modelData)
        }
        IconAction {
          iconText: root.glyphs.copy
          tooltipText: root.t("action.copy")
          onClicked: root.copyServer(row.modelData)
        }
        IconAction {
          iconText: root.glyphs.stop
          tooltipText: root.t("action.stop")
          onClicked: root.ask("stop", row.modelData)
        }
      }

      Button {
        id: openButton
        visible: row.modelData.url !== ""
        anchors.verticalCenter: parent.verticalCenter
        text: root.compact ? "" : root.t("action.open")
        iconText: root.glyphs.open
        tooltipText: root.t("action.openTip")
        fontSize: Style.font.caption
        foreground: root.ink
        fontFamily: root.fontFamily
        bordered: true
        onClicked: root.openServer(row.modelData)
      }
    }
  }

  // A service as a chip: health, glyph, name, port. Click opens it (or
  // copies the address when it isn't a web page); middle-click stops it.
  component ServiceChip: Rectangle {
    id: chip
    required property var modelData
    readonly property string healthState: root.healthOf(modelData)
    width: chipRow.implicitWidth + Style.space(16)
    height: chipRow.implicitHeight + Style.space(8)
    radius: height / 2
    color: Util.alpha(root.ink, chipHover.hovered ? 0.12 : 0.06)
    Behavior on color { ColorAnimation { duration: Style.duration(120) } }

    HoverHandler { id: chipHover; cursorShape: Qt.PointingHandCursor }
    MouseArea {
      anchors.fill: parent
      acceptedButtons: Qt.LeftButton | Qt.MiddleButton
      onClicked: function(mouse) {
        if (mouse.button === Qt.MiddleButton) root.ask("stop", chip.modelData)
        else if (chip.modelData.url !== "") root.openServer(chip.modelData)
        else root.copyText("localhost:" + chip.modelData.port)
      }
    }
    PanelToolTip {
      visible: chipHover.hovered
      text: (chip.modelData.url !== "" ? root.t("chip.open") : root.t("chip.copy"))
        + (chip.healthState !== "" ? "  ·  " + root.healthLabel(chip.healthState) : "")
    }

    Row {
      id: chipRow
      anchors.centerIn: parent
      spacing: Style.space(5)
      Rectangle {
        visible: chip.healthState !== ""
        width: Style.space(6)
        height: width
        radius: width / 2
        color: root.healthColor(chip.healthState)
        anchors.verticalCenter: parent.verticalCenter
      }
      Text {
        textFormat: Text.PlainText
        text: Model.glyph(chip.modelData.key)
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        anchors.verticalCenter: parent.verticalCenter
      }
      Text {
        textFormat: Text.PlainText
        text: root.chipName(chip.modelData)
        color: root.ink
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        anchors.verticalCenter: parent.verticalCenter
      }
      Text {
        textFormat: Text.PlainText
        text: ":" + chip.modelData.port
        color: root.accent
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        anchors.verticalCenter: parent.verticalCenter
      }
    }
  }

  // A stack that stopped: name, branch, when, its apps, and Restart.
  component RecentRow: Item {
    id: rec
    required property var modelData
    width: parent ? parent.width : 0
    implicitHeight: Math.max(Style.space(40), recCol.implicitHeight + Style.space(10))

    HoverHandler { id: recHover }
    Rectangle {
      anchors.fill: parent
      radius: Style.cornerRadius
      color: Util.alpha(root.ink, recHover.hovered ? 0.06 : 0)
    }

    Text {
      id: recGlyph
      anchors.left: parent.left
      anchors.leftMargin: Style.space(14)
      anchors.verticalCenter: parent.verticalCenter
      textFormat: Text.PlainText
      text: root.glyphs.history
      color: root.dim
      font.family: root.fontFamily
      font.pixelSize: Style.font.body
    }

    Column {
      id: recCol
      anchors.left: recGlyph.right
      anchors.leftMargin: Style.space(12)
      anchors.right: restartButton.left
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(1)
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: rec.modelData.name + (rec.modelData.branch !== "" ? "  " + root.glyphs.branch + " " + rec.modelData.branch : "")
        color: root.ink
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
        elide: Text.ElideRight
      }
      Text {
        width: parent.width
        textFormat: Text.PlainText
        text: [root.t("recent.stopped").arg(root.agoText(rec.modelData.stoppedAt)), rec.modelData.apps.join(", ")]
          .filter(function(x) { return x !== "" }).join("  ·  ")
        color: root.dim
        font.family: root.fontFamily
        font.pixelSize: Style.font.caption
        elide: Text.ElideRight
      }
    }

    Button {
      id: restartButton
      anchors.right: parent.right
      anchors.rightMargin: Style.space(4)
      anchors.verticalCenter: parent.verticalCenter
      text: root.t("action.restart")
      iconText: root.glyphs.restart
      tooltipText: root.t("action.restartTip")
      fontSize: Style.font.caption
      foreground: root.ink
      fontFamily: root.fontFamily
      bordered: true
      onClicked: root.ask("restart", rec.modelData)
    }
  }
}
