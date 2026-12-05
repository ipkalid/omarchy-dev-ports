# Dev Ports

**Every dev server you have running, one click away.** Dev Ports is an
[Omarchy](https://omarchy.org) bar widget that finds the development servers
on your machine, groups them by project, tells you what each one is and
whether it is healthy, and opens any of them in your browser.

![Dev Ports panel](preview.png)

No more `lsof -i`, guessing which port Vite picked this time, or hunting for
the terminal that is running your stack.

## What it does

- **Groups servers by project.** Everything started from the same repository
  lands in one group, named after the project with its git branch, so two
  worktrees of one repo are easy to tell apart. In a monorepo each app is
  named after its folder (`web`, `admin`, `api`).
- **Knows what each server is.** Vite, Next.js, Nuxt, Astro, SvelteKit,
  Remix, Angular, Storybook, Docusaurus, Django, Flask, FastAPI, Rails,
  Laravel, Phoenix, Spring Boot, Hugo, Go, Rust, Bun, Deno, Node and more,
  each with its icon.
- **Shows health at a glance.** While the panel is open, a dot on each app
  turns green when it responds, amber on a server error and red when it has
  stopped answering, so a broken build is visible before you open the tab.
- **Opens anything in one click,** or every app of a project at once.
- **Jumps to the terminal running it,** including the right tmux pane, so
  the logs are one key away.
- **Puts your app on your phone.** Servers reachable from your network get a
  **LAN** tag and a QR code for your Wi-Fi address.
- **Stops a server or the whole stack.** Stopping one app never takes down
  the rest; *Stop stack* stops the command that launched them all.
- **Shows Docker too.** Containers with a published port appear as compact
  chips under their Compose project, with Docker's own health check.
- **Stays out of the way.** The bar icon only appears while something is
  running.

## Install

```bash
omarchy plugin add https://github.com/ipkalid/omarchy-dev-ports --enable
```

The widget is added to the right side of the bar. Move it like any other
widget, for example:

```bash
omarchy bar move ipkalid.devports --section right
```

### Requirements

Already on a standard Omarchy install:

- `python3`, `ss` (iproute2), `xdg-open`, `wl-copy`, `notify-send`, `hyprctl`

Optional:

- `docker` to list containers
- `qrencode` (the Arch package of the same name) for the phone QR code
- `tmux` is detected automatically for *Go to terminal*

## Remove

```bash
omarchy plugin remove ipkalid.devports
rm -rf ~/.local/state/ipkalid-devports   # optional: pinned projects
```

## Using it

Click the `<>` icon in the bar. Right-click it to rescan.

| Where | What you can do |
| --- | --- |
| App row | Open in browser · go to its terminal · phone QR · copy URL (or middle-click) · stop |
| Project header | Click the name to open the folder · pin to top · open all apps · stop the stack |
| Service chip | Click to open or copy the address · middle-click to stop |

### Keyboard

| Key | Action |
| --- | --- |
| ↑ ↓ or j k | Move |
| Enter | Open in browser |
| 1 – 9 | Open the nth app |
| / | Filter by app, port, framework, project or branch |
| t | Go to its terminal |
| q | Phone QR code |
| c | Copy URL |
| x | Stop the app |
| S | Stop the whole stack |
| o | Open every app in the project |
| f | Open the project folder |
| p | Pin or unpin the project |
| r | Rescan |
| Esc | Clear the filter, close |

### Settings

Open the widget's settings from Omarchy's bar settings.

| Setting | Default | |
| --- | --- | --- |
| Show server type | on | Framework name and icon; off shows the command instead |
| Show count on bar icon | off | A badge with the number of running servers |
| Density | Auto | Compact puts each app on one line; Auto switches above 8 apps |
| Hide when nothing is running | on | |
| Include Docker containers | on | |
| Health checks | on | Localhost only, and only while the panel is open |
| Notify when a server stops | off | When a server exits on its own |
| Confirm before stopping | on | |
| Refresh interval | 5 s | While the panel is closed; open, it rescans every 2 s |
| Ignored ports | | Comma-separated, e.g. `9229,24678` |

## What counts as a dev server

A listening TCP port is shown when the process belongs to you, runs from a
project folder inside your home directory (one with a `package.json`,
`pyproject.toml`, `Cargo.toml`, `go.mod`, `.git` and so on), and is a
language runtime, a known dev tool, or a program built inside your home.
Installed apps that happen to listen on a port (editors, chat apps, game
launchers) are left out. Docker containers are shown when they publish a
port.

A project is the git repository (or worktree) the server runs in, or the
outermost workspace root when there is no git repository.

## Privacy and safety

Dev Ports runs inside Omarchy's shell, so it is careful about what it does.

- **Reading.** It reads `ss`, `/proc` (command lines, working directories,
  memory and CPU of your own processes), `docker ps`, your git `HEAD` files
  and `hyprctl clients`. It sends nothing anywhere.
- **Network.** The only connections it makes are the health checks: one
  `GET /` to each of your apps on `localhost`, every 10 seconds while the
  panel is open. Turn them off with *Health checks*. A one-time TLS check per
  server decides between `http` and `https`, also on `localhost` only.
- **Stopping.** *Stop* sends `SIGTERM` to that server and the processes it
  started. Every target is held by a pidfd and re-checked (start time, and
  for children, a parent that is still alive) before it is signalled, so a
  process ID the system has reused is never hit. *Stop stack* does the same
  for the launcher (`npm run dev`, `bun run stack`, ...) that the servers run
  under; the launcher is detected only among your own runtimes and dev tools
  in the same repository, never an editor, terminal or app. Containers are
  stopped with `docker stop`.
- **Nothing is saved about your commands.** Command lines are read live
  from `/proc` to name and group servers and are never written to disk.
  (Versions 2.0.0 to 2.0.2 kept stopped stacks' commands for a Restart
  button; that feature was removed in 2.1.0, and the file those versions
  saved is deleted on the first scan.)
- **Displayed text.** Project names, branches and command lines are shown as
  plain text, never as rich text.
- **Files it writes.** `~/.local/state/ipkalid-devports/pins.json` (the
  folders of pinned projects), created owner-only (`0700`
  folder, `0600` files); copies left readable by an older version are
  tightened, and links are refused. Small caches go in `$XDG_RUNTIME_DIR`.
  It never changes your projects or your configuration.
- **Health checks** have one 4-second deadline per batch; a server that
  never finishes answering counts as down and can't stall later checks.

## How it works

| File | |
| --- | --- |
| `manifest.json` | Plugin manifest and settings |
| `DevPorts.qml` | The bar icon and the panel |
| `Model.js` | Parsing, validation, grouping, filtering (pure JavaScript) |
| `bin/devports.py` | The scanner and the few actions: `scan`, `health`, `focus`, `stop`, `stop-tree`, `stop-container`, `pin`, `qr` |
| `i18n/en.json` | Strings |

The panel runs `devports.py scan` on a timer and reads one JSON document.
Rows only rebuild when the set of servers changes; memory, CPU and health
update in place.

## Development

```bash
node tests/model.test.js
python3 -m unittest discover tests
```

Saved changes under `~/.config/omarchy/plugins/` reload automatically; if a
change does not apply, run `omarchy restart shell`.

## License

[MIT](LICENSE) © Khalid Alhazmi
