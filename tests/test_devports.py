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

    def test_restart_takes_only_recorded_ids(self):
        self.assertFalse(devports.restart("; rm -rf ~")["ok"])
        self.assertFalse(devports.restart("000000000000")["ok"])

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


if __name__ == "__main__":
    unittest.main()
