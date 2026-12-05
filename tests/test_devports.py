"""Scanner and QML source checks. Run: python3 -m unittest discover tests"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bin"))
import devports  # noqa: E402


def blocks(source, type_name):
    for m in re.finditer(rf"(?<![\w.]){type_name}\s*\{{", source):
        depth, own = 0, []
        for i in range(m.end() - 1, len(source)):
            c = source[i]
            depth += c == "{"
            depth -= c == "}"
            if depth == 0:
                break
            if depth == 1 and c not in "{}":
                own.append(c)
        yield source.count("\n", 0, m.start()) + 1, "".join(own)


class QmlTests(unittest.TestCase):
    src = (ROOT / "DevPorts.qml").read_text()

    def test_every_text_is_plain_text(self):
        found = 0
        for line, body in blocks(self.src, "Text"):
            found += 1
            self.assertRegex(body, r"textFormat:\s*Text\.PlainText", f"DevPorts.qml:{line}")
        self.assertGreaterEqual(found, 10)

    def test_no_endless_animations(self):
        self.assertNotIn("Animation.Infinite", self.src)

    def test_durations_use_style_duration(self):
        for m in re.finditer(r"duration:\s*([^\n;]+)", self.src):
            self.assertIn("Style.duration(", m.group(1))

    def test_commands_are_argument_arrays(self):
        self.assertNotIn("bar.run(", self.src)
        for m in re.finditer(r"execDetached\(([^)]*)", self.src):
            self.assertTrue(m.group(1).strip().startswith(("[", "cmd", "helperCmd(")), m.group(0))

    def test_omarchy_sinks_get_no_process_text(self):
        # Tooltips, hero and confirm text are built from translations and numbers only.
        # ConfirmDialog's message is plain text, so it may carry a command.
        for m in re.finditer(r"(tooltipText|meta|title):\s*([^\n]+)", self.src):
            self.assertNotRegex(m.group(2), r"\.(command|name|display|branch|type)\b", m.group(0))


class ClassifyTests(unittest.TestCase):
    def match(self, text):
        for key, _label, rx in devports.FRAMEWORK_RES:
            if rx.search(text):
                return key
        return None

    def test_known_frameworks(self):
        self.assertEqual(self.match("vite --port 5173"), "vite")
        self.assertEqual(self.match("next dev --turbo"), "next")
        self.assertEqual(self.match("next-server (v15.0.0)"), "next")
        self.assertEqual(self.match("manage.py runserver"), "django")
        self.assertEqual(self.match("storybook dev -p 6006"), "storybook")
        self.assertEqual(self.match("vitepress dev docs"), "vitepress")
        self.assertEqual(self.match("ng serve"), "angular")

    def test_folder_names_do_not_decide_the_type(self):
        # The scanner matches basenames, so a path only contributes its last part.
        args = ["node", "/home/u/django-site/server.js"]
        text = " ".join(a.rstrip("/").rsplit("/", 1)[-1] for a in args)
        self.assertIsNone(self.match(text))

    def test_launchers_exclude_shells_and_apps(self):
        for name in ("bash", "zsh", "fish", "t3code", "claude", "code", "kitty"):
            self.assertNotIn(name, devports.LAUNCHERS)

    def test_monorepo_groups_by_repo_and_names_apps(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=devports.HOME) as t:
            root = Path(t) / "mono"
            (root / "apps/web").mkdir(parents=True)
            (root / "apps/api").mkdir(parents=True)
            (root / "package.json").write_text('{"name": "@acme/mono", "workspaces": ["apps/*"]}')
            (root / "apps/web/package.json").write_text("{}")
            (root / "apps/api/package.json").write_text("{}")
            self.assertEqual(devports.repo_root(root / "apps/web"), root)
            self.assertEqual(devports.repo_name(root), "mono")
            self.assertEqual(devports.app_dir(root / "apps/web", [], root), root / "apps/web")
            # Started from the root: the script path says which app it is.
            self.assertEqual(devports.app_dir(root, ["bun", "--watch", "apps/api/index.ts"], root), root / "apps/api")
            self.assertEqual(devports.app_dir(root, ["bun", "run", "dev"], root), root)

    def test_docker_port_ranges_expand(self):
        line = '{"ID": "abcdef123456", "Image": "minio/minio", "Names": "m", "Ports": "127.0.0.1:9000-9001->9000-9001/tcp", "Labels": ""}'
        orig = devports.subprocess.run
        devports.subprocess.run = lambda cmd, **k: devports.subprocess.CompletedProcess(cmd, 0, line if cmd[1] == "ps" else "", "")
        try:
            rows = devports.docker_rows()
        finally:
            devports.subprocess.run = orig
        self.assertEqual(rows[0]["port"], 9000)
        self.assertEqual(rows[0]["extraPorts"], [9001])

    def test_tilde(self):
        self.assertEqual(devports.tilde(devports.HOME), "~")
        self.assertEqual(devports.tilde(devports.HOME / "Work/x"), "~/Work/x")

    def test_stop_never_takes_the_group(self):
        # Stopping one app must not stop its stack: no killpg anywhere.
        src = (ROOT / "bin/devports.py").read_text()
        self.assertNotIn("killpg", src)

    def test_health_only_probes_localhost(self):
        self.assertEqual(devports.health(["http://example.com:80/", "file:///etc/passwd"]), {})

    def test_qr_only_encodes_lan_urls(self):
        self.assertFalse(devports.qr("http://evil.example/")["ok"])

    def test_pin_rejects_paths_outside_home(self):
        self.assertFalse(devports.toggle_pin("/etc")["ok"])

    def test_lan_ip_is_private(self):
        ip = devports.lan_ip()
        if ip:
            self.assertRegex(ip, r"^(192\.168|10|172\.(1[6-9]|2\d|3[01]))\.")

    def test_stop_refuses_a_recycled_pid(self):
        self.assertEqual(devports.stop(1, 123456789)["ok"], False)

    def test_stop_container_validates_id(self):
        self.assertEqual(devports.stop_container("; rm -rf /")["ok"], False)


class ReviewFixTests(unittest.TestCase):
    """Marketplace review: private state files, no saved commands, pidfd
    stop, health deadline."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.old_state = devports.STATE_DIR
        devports.STATE_DIR = Path(self.tmp.name) / "state"
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        devports.STATE_DIR = self.old_state
        self.tmp.cleanup()

    def spawn(self, *args, **kw):
        import subprocess
        p = subprocess.Popen(list(args), **kw)
        self.procs.append(p)
        return p

    def wait_for(self, cond, timeout=5):
        import time
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    # --- state files are private ---------------------------------------------

    def test_state_is_written_owner_only(self):
        import os
        devports.save_json(devports.STATE_DIR / "pins.json", ["/x"])
        self.assertEqual(os.stat(devports.STATE_DIR).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(devports.STATE_DIR / "pins.json").st_mode & 0o777, 0o600)
        self.assertEqual([p.name for p in devports.STATE_DIR.iterdir()], ["pins.json"])

    def test_old_readable_copies_are_tightened_and_links_refused(self):
        import os
        d = devports.STATE_DIR
        d.mkdir(mode=0o755)
        f = d / "pins.json"
        f.write_text("[]")
        os.chmod(f, 0o644)
        self.assertEqual(devports.load_json(f, []), [])
        self.assertEqual(os.stat(f).st_mode & 0o777, 0o600)
        f.unlink()
        other = Path(self.tmp.name) / "elsewhere.json"
        other.write_text('{"x": 1}')
        f.symlink_to(other)
        self.assertEqual(devports.load_json(f, []), [])

    # --- stop holds every target by a pidfd ---------------------------------

    def test_stop_tree_stops_the_whole_tree(self):
        import subprocess
        p = self.spawn(sys.executable, "-c",
                       "import subprocess,sys,time; subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); time.sleep(30)")
        self.assertTrue(self.wait_for(lambda: devports.children_map().get(p.pid)))
        child = devports.children_map()[p.pid][0]
        start = devports.stat_fields(p.pid)[2]
        r = devports.stop_tree(p.pid, start)
        self.assertEqual(r, {"ok": True, "signalled": 2})
        p.wait(timeout=5)
        self.assertTrue(self.wait_for(lambda: devports.stat_fields(child) is None or
                                      Path(f"/proc/{child}/stat").read_text().split(") ")[1][0] == "Z"))
        del subprocess

    def test_stop_tree_refuses_a_different_start_time(self):
        p = self.spawn(sys.executable, "-c", "import time; time.sleep(30)")
        start = devports.stat_fields(p.pid)[2]
        self.assertEqual(devports.stop_tree(p.pid, start + 1), {"ok": False, "error": "gone"})
        self.assertIsNone(p.poll())

    def test_stop_signals_only_through_pidfds(self):
        src = (ROOT / "bin/devports.py").read_text()
        self.assertNotIn("os.kill(", src)
        self.assertIn("pidfd_send_signal(pinned[p], signal.SIGTERM)", src)

    # --- health has one deadline --------------------------------------------

    def test_a_trickling_server_cannot_hold_the_health_helper(self):
        # Headers arrive one byte every 0.5 s, forever: no single socket read
        # ever times out, so only the batch deadline can end the probe.
        import socket
        import subprocess
        import threading
        import time
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        port = srv.getsockname()[1]
        stop = threading.Event()

        def trickle():
            conn, _ = srv.accept()
            conn.recv(4096)
            conn.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
            while not stop.is_set():
                try:
                    conn.sendall(b"a")
                except OSError:
                    break
                time.sleep(0.5)
            conn.close()

        threading.Thread(target=trickle, daemon=True).start()
        try:
            t0 = time.time()
            out = subprocess.run([sys.executable, "-I", str(ROOT / "bin/devports.py"), "health",
                                  f"http://127.0.0.1:{port}/"], capture_output=True, text=True, timeout=20)
            took = time.time() - t0
            self.assertGreaterEqual(took, devports.HEALTH_DEADLINE_SEC - 0.5)
            self.assertLess(took, devports.HEALTH_DEADLINE_SEC + 3)
            self.assertIn('"down"', out.stdout)
        finally:
            stop.set()
            srv.close()
    # --- 2.0.2 follow-ups ---------------------------------------------------

    def launch_stack(self, base, sub):
        """A launcher started from repo/<sub> that runs two web servers."""
        import socket
        ports = []
        for _ in range(2):
            with socket.socket() as t:
                t.bind(("127.0.0.1", 0))
                ports.append(t.getsockname()[1])
        repo = base / "repo"
        (repo / sub).mkdir(parents=True)
        (repo / ".git").mkdir()
        (repo / ".git/HEAD").write_text("ref: refs/heads/main\n")
        (repo / "package.json").write_text('{"name": "repo"}')
        code = ("import subprocess,sys,time\n"
                + "".join(f"subprocess.Popen([sys.executable,'-m','http.server','--bind','127.0.0.1','{p}'],"
                          "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n" for p in ports)
                + "time.sleep(60)\n")
        (repo / sub / "launch.py").write_text(code)
        p = self.spawn(sys.executable, "launch.py", cwd=repo / sub)
        import socket as so

        def up():
            for port in ports:
                try:
                    so.create_connection(("127.0.0.1", port), timeout=0.2).close()
                except OSError:
                    return False
            return True
        self.assertTrue(self.wait_for(up, 10))
        return p, repo

    def test_stacks_are_shown_and_stopped_but_never_saved(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=devports.HOME) as t:
            p, repo = self.launch_stack(Path(t), "tools/dev")
            d = devports.scan([])
            self.assertNotIn("recent", d)
            g = [g for g in d["groups"] if g["path"] == str(repo)][0]
            self.assertEqual(g["stack"]["pid"], p.pid)
            self.assertTrue(devports.stop_tree(g["stack"]["pid"], g["stack"]["start"])["ok"])
            p.wait(timeout=5)
            devports.scan([])
            saved = [x.name for x in devports.STATE_DIR.iterdir()] if devports.STATE_DIR.exists() else []
            self.assertNotIn("history.json", saved)

    def test_history_from_older_versions_is_deleted(self):
        d = devports.STATE_DIR
        d.mkdir(mode=0o700)
        for name in ("history.json", "history.tmp", "pins.tmp"):
            (d / name).write_text("{}")
        devports.scan([])
        for name in ("history.json", "history.tmp", "pins.tmp"):
            self.assertFalse((d / name).exists(), name)

    def test_no_command_is_ever_replayed(self):
        import subprocess
        r = subprocess.run([sys.executable, "-I", str(ROOT / "bin/devports.py"), "restart", "abcdefabcdef"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        src = (ROOT / "bin/devports.py").read_text()
        self.assertNotIn("xdg-terminal-exec", src)

    def test_tls_probe_has_a_total_deadline(self):
        import socket
        import threading
        import time
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        stop = threading.Event()

        def trickle():
            conn, _ = srv.accept()
            while not stop.is_set():
                try:
                    conn.sendall(b"\x16")
                except OSError:
                    break
                time.sleep(0.1)
            conn.close()

        threading.Thread(target=trickle, daemon=True).start()
        try:
            t0 = time.time()
            self.assertFalse(devports.probe_tls(port, 1, {}))
            self.assertLess(time.time() - t0, 1.0)
        finally:
            stop.set()
            srv.close()


if __name__ == "__main__":
    unittest.main()
