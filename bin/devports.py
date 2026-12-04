#!/usr/bin/env python3
"""Local dev servers, grouped by the project folder they run from.

`devports.py scan` prints one JSON document for the Dev Ports bar widget:
every TCP listener owned by this user that looks like a development server,
what kind of server it is, and which project it belongs to. `stop` sends
SIGTERM to a server after checking it is still the same process.

Only reads /proc and `ss`; never executes anything it finds.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import shlex
import shutil
import stat as statmod
import signal
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
UID = os.getuid()
MAX_ROWS = 200
CLK_TCK = os.sysconf("SC_CLK_TCK")

# Files that mark the root of a project. The nearest one above a server's
# working directory names its group.
PROJECT_MARKERS = (
    "package.json", "deno.json", "deno.jsonc", "bun.lockb",
    "pyproject.toml", "requirements.txt", "manage.py", "Pipfile", "setup.py",
    "Cargo.toml", "go.mod", "Gemfile", "composer.json", "mix.exs",
    "pom.xml", "build.gradle", "build.gradle.kts", "Makefile", ".git",
)

# (key, label, pattern over the process's own command line and its parents').
# Order matters: the first match wins, so specific tools come before the
# runtimes that host them.
FRAMEWORKS = (
    ("storybook", "Storybook", r"\bstorybook\b|storybook-server"),
    ("vitepress", "VitePress", r"\bvitepress\b"),
    ("nuxt", "Nuxt", r"\bnuxi?\b"),
    ("next", "Next.js", r"\bnext(-server)?\b(?!-)"),
    ("remix", "Remix", r"\bremix\b"),
    ("astro", "Astro", r"\bastro\b"),
    ("sveltekit", "SvelteKit", r"svelte-kit|@sveltejs"),
    ("angular", "Angular", r"\bng serve\b|@angular/cli|angular-devkit"),
    ("gatsby", "Gatsby", r"\bgatsby\b"),
    ("expo", "Expo", r"\bexpo\b|react-native start|\bmetro\b"),
    ("docusaurus", "Docusaurus", r"\bdocusaurus\b"),
    ("vite", "Vite", r"\bvite\b"),
    ("webpack", "Webpack", r"webpack(-dev-server| serve)"),
    ("parcel", "Parcel", r"\bparcel\b"),
    ("eleventy", "Eleventy", r"\beleventy\b|@11ty"),
    ("wrangler", "Wrangler", r"\bwrangler\b|workerd"),
    ("firebase", "Firebase", r"firebase(-tools)? emulators"),
    ("convex", "Convex", r"\bconvex dev\b"),
    ("json-server", "json-server", r"json-server"),
    ("django", "Django", r"manage\.py\s+runserver|django"),
    ("flask", "Flask", r"\bflask\b"),
    ("fastapi", "FastAPI", r"\bfastapi\b"),
    ("uvicorn", "Uvicorn", r"\buvicorn\b"),
    ("gunicorn", "Gunicorn", r"\bgunicorn\b"),
    ("streamlit", "Streamlit", r"\bstreamlit\b"),
    ("jupyter", "Jupyter", r"\bjupyter|ipykernel_launcher|jupyter-lab"),
    ("mkdocs", "MkDocs", r"\bmkdocs\b"),
    ("python-http", "http.server", r"-m\s+http\.server"),
    ("rails", "Rails", r"\brails\b|bin/dev\b"),
    ("puma", "Puma", r"\bpuma\b"),
    ("jekyll", "Jekyll", r"\bjekyll\b"),
    ("laravel", "Laravel", r"artisan\s+serve"),
    ("symfony", "Symfony", r"symfony\s+(server|serve)"),
    ("php", "PHP", r"\bphp\b.*\s-S\s"),
    ("hugo", "Hugo", r"\bhugo\b"),
    ("phoenix", "Phoenix", r"phx\.server"),
    ("spring", "Spring Boot", r"spring-boot|bootRun"),
    ("dotnet", ".NET", r"\bdotnet\b"),
    ("air", "Go (air)", r"\bair\b"),
    ("cargo", "Rust", r"\bcargo\b"),
    ("go", "Go", r"\bgo run\b"),
    ("bun", "Bun", r"\bbun\b"),
    ("deno", "Deno", r"\bdeno\b"),
    ("nodemon", "Node (nodemon)", r"\bnodemon\b"),
    ("tsx", "Node (tsx)", r"\btsx\b|ts-node"),
)
FRAMEWORK_RES = tuple((k, label, re.compile(p)) for k, label, p in FRAMEWORKS)

# Plain runtimes: a listener whose own executable is one of these counts as a
# dev server only when it runs from inside a project folder.
RUNTIMES = {
    "node": ("node", "Node.js"), "bun": ("bun", "Bun"), "deno": ("deno", "Deno"),
    "python": ("python", "Python"), "ruby": ("ruby", "Ruby"), "php": ("php", "PHP"),
    "java": ("java", "Java"), "beam.smp": ("phoenix", "Elixir"), "dotnet": ("dotnet", ".NET"),
}

# Dev tools that ship as their own binary rather than on a runtime.
DEV_BINARIES = {"hugo": ("hugo", "Hugo"), "workerd": ("wrangler", "Wrangler"),
                "caddy": ("binary", "Caddy"), "air": ("air", "Go (air)"),
                "zola": ("binary", "Zola"), "mdbook": ("binary", "mdBook")}

# Group leaders whose whole job may be stopped with the server.
LAUNCHERS = {"npm", "npx", "pnpm", "yarn", "bun", "bunx", "deno", "node", "make", "just",
             "uv", "poetry", "pipenv", "cargo", "go", "air", "turbo", "nx", "concurrently",
             "foreman", "overmind", "bin/dev", "rails", "mix", "gradle", "mvn", "dotnet"}

# Shells and terminals end the walk up the process tree: anything above them
# is the desktop, not the dev server's tooling.
TREE_STOP = {"bash", "zsh", "fish", "sh", "dash", "nu", "tmux: server", "tmux",
             "zellij", "kitty", "alacritty", "foot", "ghostty", "systemd", "code",
             "cursor", "nvim", "vim", "emacs", "sshd"}

# Folders whose programs are installed apps, not your projects.
APP_DIRS = (HOME / ".local/share", HOME / ".cache", HOME / ".steam",
            HOME / ".var", HOME / ".npm", HOME / ".bun/install", HOME / ".vscode",
            HOME / ".cursor", HOME / ".claude", HOME / ".config")

DOCKER_TYPES = {
    "postgres": ("postgresql", "PostgreSQL"), "mysql": ("mysql", "MySQL"),
    "mariadb": ("mysql", "MariaDB"), "redis": ("redis", "Redis"),
    "valkey": ("redis", "Valkey"), "mongo": ("mongodb", "MongoDB"),
    "nginx": ("nginx", "nginx"), "rabbitmq": ("docker", "RabbitMQ"),
    "minio": ("docker", "MinIO"), "mailhog": ("docker", "MailHog"),
    "mailpit": ("docker", "Mailpit"), "localstack": ("docker", "LocalStack"),
    "postgis": ("postgresql", "PostGIS"), "pgvector": ("postgresql", "pgvector"),
    "elasticsearch": ("docker", "Elasticsearch"), "opensearch": ("docker", "OpenSearch"),
    "grafana": ("docker", "Grafana"), "prometheus": ("docker", "Prometheus"),
    "keycloak": ("docker", "Keycloak"), "adminer": ("docker", "Adminer"),
    "pgadmin4": ("postgresql", "pgAdmin"), "traefik": ("docker", "Traefik"),
    "portainer-ce": ("docker", "Portainer"), "n8n": ("docker", "n8n"),
    "ghost": ("docker", "Ghost"), "wordpress": ("php", "WordPress"),
    "httpd": ("docker", "Apache"), "caddy": ("docker", "Caddy"),
    "ollama": ("docker", "Ollama"), "qdrant": ("docker", "Qdrant"),
    "supabase": ("postgresql", "Supabase"), "memcached": ("docker", "Memcached"),
    "kafka": ("docker", "Kafka"), "zookeeper": ("docker", "ZooKeeper"),
}
# Ports that are not web pages; their rows get no Open button.
NON_HTTP_PORTS = {5432, 3306, 6379, 27017, 5672, 11211, 1025, 9092, 2181}


def read(path: Path, limit: int = 65536) -> str:
    try:
        with open(path, "rb") as fh:
            return fh.read(limit).decode("utf-8", "replace")
    except OSError:
        return ""


def cmdline(pid: int) -> list[str]:
    raw = read(Path(f"/proc/{pid}/cmdline"))
    return [a for a in raw.split("\0") if a][:64]


MAX_CMDLINE = 4096


def exact_cmdline(pid: int) -> list[str] | None:
    """The exact argument vector, empty arguments included, or None when it
    cannot be captured whole: too long, not valid UTF-8, or rewritten by the
    program (process.title and similar drop the final NUL)."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as fh:
            raw = fh.read(MAX_CMDLINE + 1)
    except OSError:
        return None
    if not raw or len(raw) > MAX_CMDLINE or not raw.endswith(b"\0"):
        return None
    try:
        return raw[:-1].decode("utf-8").split("\0")
    except UnicodeDecodeError:
        return None


# Arguments that look like they carry a secret. Stacks started with one are
# never written to disk, so they can't be restarted from the panel.
SECRET_ARG = re.compile(
    r"pass(word|wd|phrase)?\b|secret|token|api[-_]?key|credential|private[-_]?key|access[-_]?key|bearer|"
    r"auth[-_]?key|client[-_]?secret|authorization|cookie|^--?key\b|^--?pw\b|://[^/\s@]*:[^/\s@]*@", re.I)
# Flags whose next argument is a credential (curl-style -u user:pw, -p PASS).
SECRET_FLAG = re.compile(r"^(-u|--user|-p|--pass|-P|-H|--header|-k|--key|-a|--auth)$")


def looks_sensitive(args: list[str]) -> bool:
    """A heuristic, not a guarantee: the Remember stopped stacks setting
    turns recording off entirely."""
    for i, a in enumerate(args[1:], 1):
        if SECRET_ARG.search(a):
            return True
        if SECRET_FLAG.match(a) and i + 1 < len(args) and not args[i + 1].isdigit():
            return True
        if re.fullmatch(r"[^:/\s]+:[^/\s]+", a) and args[i - 1] in ("-u", "--user"):
            return True
    return False


def env_path(pid: int) -> str:
    raw = read(Path(f"/proc/{pid}/environ"), 1 << 18)
    for item in raw.split("\0"):
        if item.startswith("PATH="):
            return item[5:]
    return os.environ.get("PATH", "")


def program_of(pid: int, argv0: str, cwd: str) -> tuple[str, list[int]] | None:
    """The absolute path argv[0] named, when it is the very file the process
    runs (same device and inode as /proc/PID/exe). Restart runs this path,
    never a fresh PATH lookup of the recorded text."""
    try:
        exe = os.stat(f"/proc/{pid}/exe")
    except OSError:
        return None
    if not argv0:
        return None
    if "/" in argv0:
        cand = argv0 if argv0.startswith("/") else os.path.join(cwd, argv0)
    else:
        cand = shutil.which(argv0, path=env_path(pid)) or ""
    if not cand:
        return None
    try:
        st = os.stat(cand)
    except OSError:
        return None
    if (st.st_dev, st.st_ino) != (exe.st_dev, exe.st_ino) or not statmod.S_ISREG(st.st_mode):
        return None
    return os.path.abspath(cand), [st.st_dev, st.st_ino]


def record_id(rec: dict) -> str:
    """The id is a hash of everything Restart uses, so the record the panel
    showed is the one that runs."""
    blob = json.dumps([rec.get("cwd"), rec.get("program"), rec.get("programId"), rec.get("args")])
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


def valid_record(sid: str, rec) -> bool:
    if not isinstance(rec, dict):
        return False
    args, prog, pid_ = rec.get("args"), rec.get("program"), rec.get("programId")
    return (isinstance(args, list) and args and all(isinstance(a, str) for a in args)
            and isinstance(prog, str) and prog.startswith("/")
            and isinstance(pid_, list) and len(pid_) == 2 and all(isinstance(x, int) for x in pid_)
            and isinstance(rec.get("cwd"), str) and not looks_sensitive(args)
            and isinstance(rec.get("name"), str) and isinstance(rec.get("lastSeen"), int)
            and record_id(rec) == sid)


def stat_fields(pid: int) -> tuple[int, int, int] | None:
    """(ppid, pgid, start ticks) from /proc/pid/stat."""
    raw = read(Path(f"/proc/{pid}/stat"), 4096)
    end = raw.rfind(")")
    if end < 0:
        return None
    rest = raw[end + 2:].split()
    try:
        return int(rest[1]), int(rest[2]), int(rest[19])
    except (IndexError, ValueError):
        return None


def comm(pid: int) -> str:
    return read(Path(f"/proc/{pid}/comm"), 256).strip()


def boot_time() -> float:
    for line in read(Path("/proc/stat")).splitlines():
        if line.startswith("btime "):
            return float(line.split()[1])
    return time.time()


def under(path: Path, parents) -> bool:
    for p in parents:
        try:
            path.relative_to(p)
            return True
        except ValueError:
            pass
    return False


def project_root(cwd: Path) -> Path | None:
    """Nearest folder at or above cwd with a project marker, inside $HOME."""
    if not under(cwd, [HOME]) or cwd == HOME:
        return None
    p = cwd
    while p != HOME and p != p.parent:
        for m in PROJECT_MARKERS:
            if (p / m).exists():
                return p
        p = p.parent
    return None


WORKSPACE_MARKERS = ("pnpm-workspace.yaml", "turbo.json", "nx.json", "lerna.json", "go.work")


def is_workspace_root(p: Path) -> bool:
    if any((p / m).exists() for m in WORKSPACE_MARKERS):
        return True
    pkg = p / "package.json"
    if pkg.exists():
        try:
            return "workspaces" in json.loads(read(pkg))
        except (ValueError, TypeError):
            return False
    cargo = p / "Cargo.toml"
    return cargo.exists() and "[workspace]" in read(cargo)


def repo_root(start: Path) -> Path | None:
    """The folder a whole stack lives in: the git repository (or worktree)
    root, else the outermost workspace root, else the nearest project."""
    nearest = project_root(start)
    if nearest is None:
        return None
    p, workspace = start, None
    while p != HOME and p != p.parent:
        if (p / ".git").exists():
            return p
        if is_workspace_root(p):
            workspace = p
        p = p.parent
    return workspace or nearest


def app_dir(cwd: Path, args: list[str], root: Path) -> Path:
    """Which app of a monorepo a server is: the nearest project folder below
    the repo root, from the working directory, or for a server started from
    the root, from the script it runs (bun apps/api/index.ts)."""
    def nearest_below(p: Path) -> Path | None:
        while p != root and under(p, [root]) and p != p.parent:
            if any((p / m).exists() for m in PROJECT_MARKERS if m != ".git"):
                return p
            p = p.parent
        return None

    found = nearest_below(cwd)
    if found:
        return found
    for a in args[1:12]:
        if a.startswith("-") or "/" not in a or "node_modules" in a:
            continue
        f = Path(a) if a.startswith("/") else cwd / a
        if under(f, [root]) and f != root:
            found = nearest_below(f.parent if f.suffix else f)
            if found:
                return found
    return root


def repo_name(root: Path) -> str:
    """package.json name (scope dropped) beats a worktree's hashed folder."""
    pkg = root / "package.json"
    if pkg.exists():
        try:
            name = json.loads(read(pkg)).get("name")
            if isinstance(name, str) and re.fullmatch(r"[@\w./-]{1,60}", name):
                return name.split("/")[-1]
        except (ValueError, AttributeError):
            pass
    return root.name


def git_branch(root: Path) -> str:
    p = root
    while p != p.parent and under(p, [HOME]):
        git = p / ".git"
        if git.is_file():  # worktree: "gitdir: <path>"
            target = read(git, 1024).strip().removeprefix("gitdir:").strip()
            git = Path(target) if target else git
        head = read(git / "HEAD", 1024).strip() if git.exists() else ""
        if head:
            if head.startswith("ref: refs/heads/"):
                return head[16:][:60]
            return head[:7]
        p = p.parent
    return ""


def listeners() -> list[tuple[str, int, int]]:
    """(address, port, pid) for this user's TCP listeners."""
    try:
        out = subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True, timeout=4).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines()[:2000]:
        parts = line.split()
        if len(parts) < 6:
            continue
        local = parts[3]
        addr, _, port = local.rpartition(":")
        pids = re.findall(r"pid=(\d+)", line)
        if not port.isdigit() or not pids:
            continue
        addr = addr.strip("[]").split("%")[0]
        rows.append((addr, int(port), int(pids[0])))
    return rows


def classify(pid: int) -> tuple[str, str, str, int] | None:
    """(key, label, command, origin pid) or None when this isn't a dev server."""
    own = cmdline(pid)
    if not own:
        return None
    chain = [(pid, own)]
    cur = pid
    for _ in range(5):
        st = stat_fields(cur)
        if not st or st[0] <= 1:
            break
        cur = st[0]
        if comm(cur) in TREE_STOP:
            break
        args = cmdline(cur)
        if args:
            chain.append((cur, args))

    try:
        exe = Path(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return None
    exe_name = exe.name
    base = re.sub(r"[\d.]+$", "", exe_name) or exe_name
    runtime = RUNTIMES.get(base)
    if runtime is None and base.startswith("python"):
        runtime = ("python", "Python")
    # Only a language runtime, a known dev-tool binary, or a program built
    # inside your home (go run, cargo run) can be a dev server. Installed
    # apps (Electron, AppImages, editors) never are, whatever their args say.
    built_here = under(exe, [HOME]) and not under(exe, APP_DIRS)
    if runtime is None and base not in DEV_BINARIES and not built_here:
        return None

    # The command a person typed is the top of the chain (npm run dev, etc.).
    shown = " ".join(chain[-1][1])
    # Match on each argument's last path segment, so a project folder named
    # "django" or "expo-app" never decides the type.
    texts = [" ".join(a.rstrip("/").rsplit("/", 1)[-1] for a in args) for _c, args in chain]
    if re.search(r"/go-build\d*/", str(exe)):
        texts.insert(0, "go run")
    elif re.search(r"/target/(debug|release)/", str(exe)):
        texts.insert(0, "cargo")
    for key, label, rx in FRAMEWORK_RES:
        for text in texts:
            if rx.search(text):
                return key, label, shown, chain[-1][0]
    if runtime:
        return runtime[0], runtime[1], shown, chain[-1][0]
    if base in DEV_BINARIES:
        return DEV_BINARIES[base] + (shown, chain[-1][0])
    return "binary", exe_name[:40], shown, chain[-1][0]


def probe_tls(port: int, start: int, cache: dict) -> bool:
    key = f"{port}:{start}"
    if key in cache:
        return cache[key]
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ok = False

    def expired(*_):
        raise TimeoutError

    # 0.25 s per socket read, and 0.5 s in all: a server that trickles its
    # handshake can't hold the scan.
    old = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 0.5)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.25) as s:
            with ctx.wrap_socket(s, server_hostname="localhost"):
                ok = True
    except (OSError, ssl.SSLError, ValueError):
        ok = False
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)
    cache[key] = ok
    return ok


def docker_started(ids: list[str]) -> dict[str, int]:
    """Container id -> start time (epoch seconds), from one docker inspect."""
    if not ids:
        return {}
    try:
        out = subprocess.run(
            ["docker", "inspect", "--format", "{{.Id}} {{.State.StartedAt}}", *ids],
            capture_output=True, text=True, timeout=3,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    started = {}
    for line in out.splitlines():
        cid, _, stamp = line.partition(" ")
        m = re.match(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)", stamp)
        if not m:
            continue
        # StartedAt is UTC.
        started[cid[:12]] = calendar.timegm(time.strptime(m.group(0), "%Y-%m-%dT%H:%M:%S"))
    return started


def docker_rows() -> list[dict]:
    """Running containers with a published TCP port, one row per container."""
    try:
        out = subprocess.run(
            ["docker", "ps", "--format", "{{json .}}"],
            capture_output=True, text=True, timeout=3,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in out.splitlines()[:200]:
        try:
            c = json.loads(line)
        except ValueError:
            continue
        cid = str(c.get("ID", ""))[:64]
        if not re.fullmatch(r"[0-9a-f]{6,64}", cid):
            continue
        labels = dict(
            kv.split("=", 1) for kv in str(c.get("Labels", "")).split(",") if "=" in kv
        )
        wd = labels.get("com.docker.compose.project.working_dir", "")
        service = labels.get("com.docker.compose.service", "")
        name = str(c.get("Names", "")).split(",")[0][:60]
        image = str(c.get("Image", ""))[:120]
        base = image.split("@")[0].split("/")[-1].split(":")[0]
        repo, _, tag = image.split("@")[0].rpartition(":") if ":" in image.split("/")[-1] else (image, "", "")
        short_image = repo.split("/")[-1] + (":" + tag if tag and len(tag) <= 16 else "")
        key, label = DOCKER_TYPES.get(base, ("docker", service or name or base or "container"))
        ports = []
        # "0.0.0.0:5432->5432/tcp" or a range "127.0.0.1:9000-9001->9000-9001/tcp".
        for m in re.finditer(r"(?:([\d.]+|\[[^\]]*\]):)?(\d+)(?:-(\d+))?->(\d+)(?:-(\d+))?/tcp", str(c.get("Ports", ""))):
            h0, c0 = int(m.group(2)), int(m.group(4))
            h1 = int(m.group(3) or h0)
            for i in range(min(h1 - h0, 16) + 1):
                if h0 + i not in [p[0] for p in ports]:
                    ports.append((h0 + i, c0 + i, (m.group(1) or "0.0.0.0").strip("[]")))
        if not ports:
            continue
        ports.sort()
        addrs = {a for _hp, _cp, a in ports if _hp == ports[0][0]}
        rows.append({
            "key": key, "type": label[:40], "port": ports[0][0], "innerPort": ports[0][1],
            "addrs": addrs, "extraPorts": [p[0] for p in ports[1:]][:8],
            "command": " · ".join(x for x in (
                "" if label in (service, name) else (service or name), short_image) if x)[:200],
            "cwd": wd, "container": cid, "pid": 0, "start": 0, "startedAt": 0,
            "health": str(c.get("HealthStatus", "")) if str(c.get("HealthStatus", "")) in ("healthy", "unhealthy", "starting") else "",
        })
    started = docker_started([r["container"] for r in rows])
    for r in rows:
        r["startedAt"] = started.get(r["container"][:12], 0)
    return rows


def exposure(addrs: set[str]) -> str:
    if addrs & {"0.0.0.0", "::", "*"}:
        return "network"
    if all(a.startswith("127.") or a == "::1" for a in addrs):
        return "local"
    return "network"


def tilde(p: Path) -> str:
    if p == HOME:
        return "~"
    try:
        return "~/" + str(p.relative_to(HOME))
    except ValueError:
        return str(p)


STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "ipkalid-devports"
HISTORY_KEEP_SEC = 24 * 3600
STACK_PARENTS = set(LAUNCHERS) | {"python", "ruby", "php", "java"}


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{UID}")


def private_dir(path: Path) -> bool:
    """Make sure a state folder is ours and owner-only (0700)."""
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = os.lstat(path)
        if not statmod.S_ISDIR(st.st_mode) or st.st_uid != UID:
            return False
        if st.st_mode & 0o077:
            os.chmod(path, 0o700)
        return True
    except OSError:
        return False


def load_json(path: Path, default):
    """Read a state file only if it is a regular file we own (no links);
    a copy an older version left readable by others is made 0600."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return default
    try:
        st = os.fstat(fd)
        if not statmod.S_ISREG(st.st_mode) or st.st_uid != UID or st.st_size > (1 << 20):
            return default
        if st.st_mode & 0o077:
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "rb", closefd=False) as fh:
            value = json.loads(fh.read().decode("utf-8", "replace"))
        return value if isinstance(value, type(default)) else default
    except (OSError, ValueError):
        return default
    finally:
        os.close(fd)


def save_json(path: Path, value) -> None:
    """Write owner-only from creation: a fresh 0600 file, then rename."""
    if not private_dir(path.parent):
        return
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(value))
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass


def clean_old_temp() -> None:
    """Version 2.0 wrote <name>.tmp with the default umask; remove any left."""
    for name in ("history.tmp", "pins.tmp"):
        try:
            (STATE_DIR / name).unlink()
        except OSError:
            pass


def exe_base(pid: int) -> str:
    try:
        name = Path(os.readlink(f"/proc/{pid}/exe")).name
    except OSError:
        return ""
    base = re.sub(r"[\d.]+$", "", name) or name
    return "python" if base.startswith("python") else base


def owned(pid: int) -> bool:
    try:
        return os.stat(f"/proc/{pid}").st_uid == UID
    except OSError:
        return False


def stack_root(pid: int, root: Path) -> int:
    """The process that started a whole stack: climb parents while they are
    yours, a runtime or dev launcher, and run inside the same repository.
    Apps (an editor, T3 Code, a terminal) end the climb."""
    top = pid
    for _ in range(8):
        sf = stat_fields(top)
        if not sf or sf[0] <= 1:
            break
        parent = sf[0]
        if not owned(parent) or exe_base(parent) not in STACK_PARENTS:
            break
        try:
            if not under(Path(os.readlink(f"/proc/{parent}/cwd")), [root]):
                break
        except OSError:
            break
        top = parent
    return top


def children_map() -> dict[int, list[int]]:
    kids: dict[int, list[int]] = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            sf = stat_fields(int(d))
            if sf:
                kids.setdefault(sf[0], []).append(int(d))
    return kids


def descendants(pid: int, kids: dict[int, list[int]]) -> list[int]:
    out, todo = [], [pid]
    while todo and len(out) < 2000:
        p = todo.pop()
        for c in kids.get(p, []):
            out.append(c)
            todo.append(c)
    return out


def rss_kb(pid: int) -> int:
    m = re.search(r"VmRSS:\s+(\d+)", read(Path(f"/proc/{pid}/status"), 8192))
    return int(m.group(1)) if m else 0


def cpu_ticks(pid: int) -> int:
    raw = read(Path(f"/proc/{pid}/stat"), 4096)
    rest = raw[raw.rfind(")") + 2:].split()
    try:
        return int(rest[11]) + int(rest[12])
    except (IndexError, ValueError):
        return 0


def lan_ip() -> str:
    """This machine's address on the local network, the one a phone on the
    same Wi-Fi can reach: a private address on a physical card (wl*, en*,
    eth*), never a VPN, tailnet or container bridge."""
    try:
        out = subprocess.run(["ip", "-j", "-4", "addr"], capture_output=True, text=True, timeout=2).stdout
        links = json.loads(out or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""
    for link in links:
        name = str(link.get("ifname", ""))
        if not re.match(r"(wl|en|eth)", name) or link.get("operstate") == "DOWN":
            continue
        for a in link.get("addr_info", []):
            ip = str(a.get("local", ""))
            if re.match(r"(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)", ip):
                return ip
    return ""


def scan(args: list[str]) -> dict:
    include_docker = "--docker" in args
    hide = {int(x) for x in os.environ.get("DEVPORTS_IGNORE", "").split(",") if x.strip().isdigit()}
    bt = boot_time()
    now = time.time()

    tls_path = runtime_dir() / "ipkalid-devports-tls.json"
    tls_cache = load_json(tls_path, {})
    cpu_path = runtime_dir() / "ipkalid-devports-cpu.json"
    cpu_prev = load_json(cpu_path, {})
    cpu_next: dict[str, list] = {}

    by_proc: dict[tuple[int, int], dict] = {}
    info_cache: dict[int, tuple | None] = {}
    for addr, port, pid in listeners():
        if port in hide or not owned(pid):
            continue
        if pid not in info_cache:
            info_cache[pid] = classify(pid)
        info = info_cache[pid]
        if not info:
            continue
        key = (pid, port)
        if key not in by_proc:
            try:
                cwd = Path(os.readlink(f"/proc/{pid}/cwd"))
            except OSError:
                continue
            sf = stat_fields(pid)
            by_proc[key] = {
                "key": info[0], "type": info[1], "command": info[2][:300],
                "pid": pid, "port": port, "cwd": str(cwd), "addrs": {addr},
                "start": sf[2] if sf else 0,
                "startedAt": int(bt + (sf[2] / CLK_TCK)) if sf else 0,
                "args": cmdline(pid), "container": "", "health": "",
            }
        else:
            by_proc[key]["addrs"].add(addr)

    rows = list(by_proc.values())
    if include_docker:
        rows.extend(docker_rows())

    # Several listeners from one process: keep the lowest port as the server,
    # mention the others ("also :24678").
    per_pid: dict[int, list[dict]] = {}
    for r in rows:
        if r["pid"]:
            per_pid.setdefault(r["pid"], []).append(r)
    drop = set()
    for items in per_pid.values():
        items.sort(key=lambda r: r["port"])
        if len(items) > 1:
            items[0]["extraPorts"] = [r["port"] for r in items[1:]][:8]
            drop.update(id(r) for r in items[1:])
    rows = [r for r in rows if id(r) not in drop]

    ip = lan_ip()
    groups: dict[str, dict] = {}
    for r in rows[:MAX_ROWS]:
        docker_loose = bool(r["container"]) and not r["cwd"]
        cwd = Path(r["cwd"]) if r["cwd"] else HOME
        root = (repo_root(cwd) or cwd) if r["container"] else repo_root(cwd)
        if root is None:
            continue  # not run from inside one of your projects
        args = r.pop("args", [])
        app = app_dir(cwd, args, root) if not r["container"] else root
        r["app"] = "" if app == root else str(app.relative_to(root))[:60]
        inner = r.pop("innerPort", r["port"])
        http = (inner not in NON_HTTP_PORTS and r["port"] not in NON_HTTP_PORTS
                and r["key"] not in ("postgresql", "mysql", "redis", "mongodb"))
        scheme = "https" if http and probe_tls(r["port"], r["start"] or r["container"], tls_cache) else "http"
        addrs = r.pop("addrs")
        host = "localhost"
        if not (addrs & {"0.0.0.0", "::", "*", "127.0.0.1", "::1"}):
            a = sorted(addrs)[0]
            host = f"[{a}]" if ":" in a else a
        r["url"] = f"{scheme}://{host}:{r['port']}/" if http else ""
        r["exposure"] = exposure(addrs)
        r["lanUrl"] = f"{scheme}://{ip}:{r['port']}/" if http and ip and r["exposure"] == "network" else ""
        # Apps are your processes serving pages; everything else is a service.
        r["kind"] = "app" if (not r["container"] and r["url"]) else "service"
        if r["pid"]:
            r["memKb"] = rss_kb(r["pid"])
            ticks = cpu_ticks(r["pid"])
            prev = cpu_prev.get(f"{r['pid']}:{r['start']}")
            cpu_next[f"{r['pid']}:{r['start']}"] = [ticks, now]
            if prev and now - prev[1] > 0.5:
                r["cpu"] = round(100 * (ticks - prev[0]) / CLK_TCK / (now - prev[1]), 1)
            r["stackPid"] = stack_root(r["pid"], root)
        r.pop("cwd", None)
        if docker_loose:
            # Containers started with plain `docker run` have no folder.
            g = groups.setdefault("docker:", {
                "path": "", "display": "docker run", "name": "Docker",
                "branch": "", "kind": "docker", "servers": [],
            })
        else:
            gkey = str(root)
            g = groups.setdefault(gkey, {
                "path": gkey, "display": tilde(root), "name": repo_name(root) or gkey,
                "branch": git_branch(root) if under(root, [HOME]) else "",
                "kind": "project", "servers": [],
            })
        g["servers"].append(r)

    pins = set(load_json(STATE_DIR / "pins.json", []))
    clean_old_temp()
    remember = os.environ.get("DEVPORTS_HISTORY", "1") != "0"
    # Older or tampered records (no verified program, secrets) are dropped;
    # with Remember stopped stacks off, everything is.
    history = {k: v for k, v in load_json(STATE_DIR / "history.json", {}).items()
               if remember and valid_record(k, v)}
    running_ids = set()
    out = []
    for g in groups.values():
        # Apps by name, then the repo's own servers, then its containers.
        g["servers"].sort(key=lambda r: (bool(r["container"]), r.get("app", "") == "",
                                         r.get("app", "").lower(), r["port"]))
        g["newest"] = max((r["startedAt"] for r in g["servers"]), default=0)
        g["pinned"] = g["path"] in pins
        # The stack: the one launcher most of the group's servers run under,
        # when it is more than a single server stopping itself.
        tally: dict[int, int] = {}
        for r in g["servers"]:
            if r.get("stackPid"):
                tally[r["stackPid"]] = tally.get(r["stackPid"], 0) + 1
        g["stack"] = None
        if tally:
            spid = max(tally, key=tally.get)
            sf = stat_fields(spid)
            sargs = cmdline(spid)
            if sf and sargs and (tally[spid] > 1 or all(r.get("stackPid") != r["pid"] for r in g["servers"] if r["pid"] == spid)):
                try:
                    scwd = os.readlink(f"/proc/{spid}/cwd")
                except OSError:
                    scwd = g["path"]
                exact = exact_cmdline(spid)
                prog = program_of(spid, exact[0], scwd) if exact else None
                rec = None
                # Only a complete, verified, secret-free command is kept for Restart.
                if exact and prog and not looks_sensitive(exact) and under(Path(scwd), [HOME]):
                    rec = {"cwd": scwd, "program": prog[0], "programId": prog[1], "args": exact}
                    sid = record_id(rec)
                else:
                    sid = hashlib.sha256(("\0".join([scwd, *sargs])).encode()).hexdigest()[:12]
                g["stack"] = {"pid": spid, "start": sf[2], "id": sid,
                              "command": " ".join(sargs)[:200], "servers": tally[spid]}
                running_ids.add(sid)
                if rec and remember:
                    rec.update({"name": g["name"], "branch": g["branch"], "display": g["display"],
                                "lastSeen": int(now),
                                "apps": [r.get("app", "").split("/")[-1] or r["type"] for r in g["servers"] if r["kind"] == "app"][:12]})
                    history[sid] = rec
        for r in g["servers"]:
            r.pop("stackPid", None)
        out.append(g)
    out.sort(key=lambda g: (not g["pinned"], g["kind"] == "docker", -g["newest"], g["name"].lower()))

    # Stacks seen recently that are no longer running, newest first.
    history = {k: v for k, v in history.items()
               if isinstance(v, dict) and now - v.get("lastSeen", 0) < HISTORY_KEEP_SEC
               and Path(str(v.get("cwd", ""))).is_dir()}
    recent = [
        {"id": k, "name": v["name"], "branch": v.get("branch", ""), "display": v.get("display", ""),
         "command": shlex.join([v["program"], *v["args"][1:]]), "folder": v["cwd"],
         "stoppedAt": v["lastSeen"], "apps": v.get("apps", [])}
        for k, v in sorted(history.items(), key=lambda kv: -kv[1]["lastSeen"]) if k not in running_ids
    ][:5]

    if remember:
        save_json(STATE_DIR / "history.json", history)
    else:
        try:
            (STATE_DIR / "history.json").unlink()
        except OSError:
            pass
    save_json(tls_path, dict(list(tls_cache.items())[-200:]))
    save_json(cpu_path, cpu_next)
    return {"groups": out, "recent": recent, "lanIp": ip,
            "count": sum(len(g["servers"]) for g in out), "now": int(now)}


HEALTH_DEADLINE_SEC = 4


def health(urls: list[str]) -> dict:
    """Ask each local server for its page: up (any answer below 500),
    error (5xx) or down (refused, reset or no answer in time)."""
    import concurrent.futures
    import urllib.error
    import urllib.request

    ok_url = re.compile(r"https?://(localhost|127\.0\.0\.1|\[::1\]):\d{1,5}/")
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ctx),
                                         urllib.request.ProxyHandler({}))

    def one(url: str) -> str:
        try:
            with opener.open(urllib.request.Request(url, method="GET"), timeout=2) as resp:
                resp.read(1)
                return "up"
        except urllib.error.HTTPError as e:
            return "error" if e.code >= 500 else "up"
        except Exception:
            return "down"

    urls = [u for u in urls if ok_url.fullmatch(u)][:40]
    # One deadline for the whole batch: a server that trickles its answer
    # counts as down, and main() exits without waiting for its thread.
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=8)
    futures = {u: pool.submit(one, u) for u in urls}
    concurrent.futures.wait(futures.values(), timeout=HEALTH_DEADLINE_SEC)
    result = {u: (f.result() if f.done() else "down") for u, f in futures.items()}
    pool.shutdown(wait=False, cancel_futures=True)
    return result


def _tmux(*args: str) -> str:
    try:
        return subprocess.run(["tmux", *args], capture_output=True, text=True, timeout=2).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def ancestors(pid: int) -> list[int]:
    chain, cur = [pid], pid
    for _ in range(40):
        st = stat_fields(cur)
        if not st or st[0] <= 1:
            break
        cur = st[0]
        chain.append(cur)
    return chain


def focus(pid: int, start: int) -> dict:
    """Focus the window a server runs under: its terminal, editor or app.
    Inside tmux the chain ends at the tmux server, which has no window, so
    find the pane instead, select it, and focus a terminal attached to it."""
    sf = stat_fields(pid)
    if not sf or sf[2] != start or not owned(pid):
        return {"ok": False, "error": "gone"}
    try:
        clients = json.loads(subprocess.run(["hyprctl", "-j", "clients"], capture_output=True,
                                            text=True, timeout=3).stdout or "[]")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"ok": False, "error": "hyprctl"}
    by_pid = {c.get("pid"): str(c.get("address")) for c in clients if isinstance(c, dict)}

    def window_of(p: int) -> str:
        for a in ancestors(p):
            addr = by_pid.get(a, "")
            if re.fullmatch(r"0x[0-9a-f]+", addr):
                return addr
        return ""

    chain = ancestors(pid)
    addr = window_of(pid)
    if not addr and any(comm(a).startswith("tmux") for a in chain):
        chain_set = set(chain)
        for line in _tmux("list-panes", "-a", "-F", "#{pane_pid} #{session_name}:#{window_index}.#{pane_index} #{session_name}").splitlines():
            parts = line.split(" ")
            if len(parts) == 3 and parts[0].isdigit() and int(parts[0]) in chain_set:
                target, session = parts[1], parts[2]
                _tmux("select-window", "-t", target)
                _tmux("select-pane", "-t", target)
                for cl in _tmux("list-clients", "-F", "#{client_pid} #{session_name}").splitlines():
                    cpid, _, csess = cl.partition(" ")
                    if csess == session and cpid.isdigit():
                        addr = window_of(int(cpid))
                        if addr:
                            break
                break
    if not addr:
        return {"ok": False, "error": "no window"}
    # Hyprland's Lua dispatcher; addr is validated hex above.
    r = subprocess.run(["hyprctl", "dispatch", f'hl.dsp.focus({{ window = "address:{addr}" }})'],
                       capture_output=True, text=True, timeout=3)
    if "error" in (r.stdout + r.stderr).lower():
        # Older Hyprland: the classic dispatcher syntax.
        subprocess.run(["hyprctl", "dispatch", "focuswindow", f"address:{addr}"], capture_output=True, timeout=3)
    return {"ok": True}


def _alive(fd: int) -> bool:
    try:
        signal.pidfd_send_signal(fd, 0)
        return True
    except OSError:
        return False


def _pidfd(pid: int) -> int | None:
    try:
        return os.pidfd_open(pid)
    except OSError:
        return None


def stop_tree(pid: int, start: int) -> dict:
    """SIGTERM a process and everything it started, children first.

    Every target is held by a pidfd, so a PID reused by another process can
    never be signalled: the root is pinned and its start time re-checked
    through the handle; a child is accepted only if, after pinning it, it
    still names a pinned parent that is still alive (so that PID could not
    have been reused in between). Signals go through the pidfds."""
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        return {"ok": False, "error": "unsupported"}
    if pid in (os.getpid(), os.getppid()):
        return {"ok": False, "error": "not yours"}
    root_fd = _pidfd(pid)
    if root_fd is None:
        return {"ok": False, "error": "gone"}
    pinned = {pid: root_fd}
    order: list[int] = []
    try:
        sf = stat_fields(pid)
        if not sf or sf[2] != start or not _alive(root_fd):
            return {"ok": False, "error": "gone"}
        if not owned(pid):
            return {"ok": False, "error": "not yours"}
        kids = children_map()
        frontier = [pid]
        while frontier and len(order) < 2000:
            parent = frontier.pop(0)
            for c in kids.get(parent, []):
                if c in pinned or c in (os.getpid(), os.getppid()):
                    continue
                fd = _pidfd(c)
                if fd is None:
                    continue
                csf = stat_fields(c)
                if (csf and csf[0] == parent and csf[2] >= sf[2] and owned(c)
                        and _alive(fd) and _alive(pinned[parent])):
                    pinned[c] = fd
                    order.append(c)
                    frontier.append(c)
                else:
                    os.close(fd)
        sent = 0
        for p in [*reversed(order), pid]:
            try:
                signal.pidfd_send_signal(pinned[p], signal.SIGTERM)
                sent += 1
            except OSError:
                pass
        return {"ok": True, "signalled": sent}
    finally:
        for fd in pinned.values():
            os.close(fd)


def stop(pid: int, start: int) -> dict:
    """Stop one server: the server process and its own children only, never
    the stack or app that launched it."""
    return stop_tree(pid, start)


def restart(stack_id: str) -> dict:
    """Start a recently stopped stack again in a new terminal, in its folder.
    Only commands this scanner recorded itself can run; the panel passes an
    id, never a command."""
    if not re.fullmatch(r"[0-9a-f]{12}", stack_id):
        return {"ok": False, "error": "bad id"}
    entry = load_json(STATE_DIR / "history.json", {}).get(stack_id)
    # The record must be whole and still hash to the id the panel confirmed.
    if not valid_record(stack_id, entry):
        return {"ok": False, "error": "unknown"}
    cwd, program, argv = entry["cwd"], entry["program"], entry["args"]
    if not (cwd.startswith("/") and Path(cwd).is_dir() and under(Path(cwd), [HOME])):
        return {"ok": False, "error": "folder gone"}
    try:
        st = os.stat(program)
    except OSError:
        return {"ok": False, "error": "program gone"}
    # The same file that ran before (an upgrade or a swap refuses to replay).
    if [st.st_dev, st.st_ino] != entry["programId"] or not os.access(program, os.X_OK):
        return {"ok": False, "error": "program changed"}
    # Exactly the recorded vector, with the verified absolute program in
    # place of argv[0], as positional arguments, never a shell string. The
    # terminal stays open after it exits so errors stay visible.
    cmd = ["setsid", "uwsm-app", "--", "xdg-terminal-exec", f"--dir={cwd}",
           "bash", "-c", '"$@"; status=$?; echo; echo "[exited $status]"; exec bash', "devports",
           program, *argv[1:]]
    try:
        subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True}


def toggle_pin(path: str) -> dict:
    p = Path(path)
    if not (path.startswith("/") and p.is_dir() and under(p, [HOME])):
        return {"ok": False, "error": "bad path"}
    pins = load_json(STATE_DIR / "pins.json", [])
    pins = [x for x in pins if x != path] if path in pins else (pins + [path])[-50:]
    save_json(STATE_DIR / "pins.json", pins)
    return {"ok": True, "pinned": path in pins}


def qr(url: str) -> dict:
    """PNG QR code for a LAN URL, in the runtime dir."""
    if not re.fullmatch(r"https?://\d{1,3}(\.\d{1,3}){3}:\d{1,5}/", url):
        return {"ok": False, "error": "bad url"}
    out = runtime_dir() / "ipkalid-devports-qr.png"
    try:
        subprocess.run(["qrencode", "-o", str(out), "-s", "8", "-m", "2", "--", url],
                       check=True, capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "error": str(e)[:200]}
    return {"ok": True, "path": str(out)}


def stop_container(cid: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{6,64}", cid):
        return {"ok": False, "error": "bad id"}
    try:
        r = subprocess.run(["docker", "stop", cid], capture_output=True, text=True, timeout=20)
        return {"ok": r.returncode == 0}
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "error": str(e)}


def main() -> int:
    a = sys.argv[1:]
    num = lambda x: x.isdigit()  # noqa: E731
    if not a or a[0] == "scan":
        result = scan(a[1:])
    elif a[0] == "health":
        print(json.dumps(health(a[1:])), flush=True)
        os._exit(0)   # don't wait for a probe thread still stuck on a socket
    elif a[0] in ("stop", "stop-tree", "focus") and len(a) == 3 and num(a[1]) and num(a[2]):
        result = {"stop": stop, "stop-tree": stop_tree, "focus": focus}[a[0]](int(a[1]), int(a[2]))
    elif a[0] == "stop-container" and len(a) == 2:
        result = stop_container(a[1])
    elif a[0] == "restart" and len(a) == 2:
        result = restart(a[1])
    elif a[0] == "pin" and len(a) == 2:
        result = toggle_pin(a[1])
    elif a[0] == "qr" and len(a) == 2:
        result = qr(a[1])
    else:
        print("usage: devports.py scan [--docker] | health URL... | stop|stop-tree|focus PID START"
              " | stop-container ID | restart ID | pin PATH | qr URL", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
