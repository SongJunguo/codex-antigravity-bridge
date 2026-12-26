"""Install and exercise both MCP registrations in a disposable home, offline."""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "codex-antigravity-bridge"


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="bridge home ")))
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.codex = self.home / ".codex/config.toml"
        self.mcp = self.home / ".gemini/config/mcp_config.json"
        self.config = self.mcp.with_name("config.json")
        self.sidecar = self.mcp.parent / "sidecars" / NAME / "sidecar.json"
        self.runtime = self.home / ".local/share" / NAME / "runtime"

    def install(self, *flags, ok=True):
        proc = subprocess.run(
            [sys.executable, "-IB", "install.py", *flags], env=self.env, cwd=ROOT,
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(proc.returncode == 0, ok, proc.stderr + proc.stdout)

    def files(self):
        return {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

    def test_new_install_and_stdio_handshakes(self):
        self.install()
        self.install("--doctor")
        self.assertTrue(json.loads(self.config.read_text())["sidecars"][NAME]["enabled"])
        self.assertTrue(self.sidecar.is_file())
        requests = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "offline-test", "version": "1"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list", "params": {}},
        ]
        stdin = "".join(json.dumps(dict(r, jsonrpc="2.0")) + "\n" for r in requests)
        for target, entry in (
            ("antigravity", tomllib.loads(self.codex.read_text())["mcp_servers"]["cab-antigravity"]),
            ("codex", json.loads(self.mcp.read_text())["mcpServers"]["cab-codex"]),
        ):
            with self.subTest(target=target):
                self.assertIn(str(self.runtime / "bridge.py"), entry["args"])
                proc = subprocess.run(
                    [entry["command"], *entry["args"]], input=stdin, text=True, capture_output=True,
                    cwd=self.home, env=self.env, timeout=10, check=True,
                )
                replies = [json.loads(line) for line in proc.stdout.splitlines()]
                self.assertEqual([r["id"] for r in replies], [1, 2])
                self.assertIn("tools", replies[0]["result"]["capabilities"])
                names = [t["name"] for t in replies[1]["result"]["tools"]]
                self.assertCountEqual(names, [target + "-app", target + "-app-reply", target + "-app-models"])

    def test_upgrade_only_recognizes_installed_bridge(self):
        self.install("--upgrade", ok=False)
        self.assertFalse(self.files())
        self.install()
        before = self.files()
        self.install("--upgrade")
        self.assertEqual(self.files(), before)
        for path in (self.sidecar, self.runtime / "agy_models.py", self.runtime / "bridge.py"):
            with self.subTest(path=path.name):
                path.write_text("# local change")
                edited = self.files()
                self.install("--upgrade", ok=False)
                self.assertEqual(self.files(), edited)
                path.write_bytes(before[path])
        (self.runtime / "user_module.py").write_text("# user module")
        edited = self.files()
        self.install("--upgrade", ok=False)
        self.assertEqual(self.files(), edited)

    def test_upgrade_rolls_back_existing_and_new_modules_on_concurrent_edit(self):
        spec = importlib.util.spec_from_file_location("installer", ROOT / "install.py")
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        self.runtime.mkdir(parents=True)
        bridge = self.runtime / "bridge.py"
        bridge.write_bytes(b"previous")
        digest = hashlib.sha256(bridge.read_bytes()).hexdigest()
        allowed = {hashlib.sha256(f"{digest}  bridge.py\n".encode()).hexdigest()}
        plan = installer.runtime_plan(self.runtime, ("agy_models", "bridge"), True, False, True, allowed)
        self.codex.parent.mkdir()
        self.codex.write_bytes(b"# concurrent edit")
        before = self.files()
        with self.assertRaisesRegex(ValueError, "Concurrent edit"):
            installer.apply(plan + [(self.codex, b"# original", b"# original")])
        self.assertEqual(self.files(), before)
        installer.apply(plan)
        for name in ("bridge.py", "agy_models.py"):
            self.assertEqual((self.runtime / name).read_bytes(), (ROOT / "runtime" / name).read_bytes())

    def test_reinstall_and_uninstall_preserve_other_entries(self):
        self.codex.parent.mkdir()
        self.mcp.parent.mkdir(parents=True)
        self.codex.write_text('# keep me\n[mcp_servers.antigravity]\ncommand = "other"\n')
        self.mcp.write_text('{"mcpServers":{"codex":{"command":"other"}},"extra":1}')
        self.config.write_text('{"sidecars":{"other":{"enabled":true}},"setting":false}')
        originals = self.files()
        self.install()
        installed = self.files()
        self.install()
        self.assertEqual(self.files(), installed)
        self.install("--uninstall")
        self.assertFalse(self.sidecar.exists())
        self.assertFalse((self.runtime / "bridge.py").exists())
        self.assertIn("# keep me", self.codex.read_text())
        for path, before in originals.items():
            parse = tomllib.loads if path == self.codex else json.loads
            self.assertEqual(parse(path.read_text()), parse(before.decode()))

    def test_app_augmented_sidecar_registration(self):
        self.install()
        config = json.loads(self.config.read_bytes())
        entry = config["sidecars"][NAME]
        entry.update(projectId="example", schemaVersion=1)
        self.config.write_text(json.dumps(config))
        self.install("--doctor")
        self.install("--upgrade")
        self.install()
        self.assertEqual(json.loads(self.config.read_bytes()), config)
        entry["custom"] = True
        self.config.write_text(json.dumps(config))
        self.install("--uninstall", ok=False)
        del entry["custom"]
        self.config.write_text(json.dumps(config))
        self.install("--uninstall")
        self.assertNotIn(NAME, json.loads(self.config.read_bytes())["sidecars"])

    def test_registration_conflict_leaves_home_untouched(self):
        self.mcp.parent.mkdir(parents=True)
        self.mcp.write_text('{"mcpServers":{"cab-codex":{"command":"existing"}}}')
        before = self.files()
        self.install(ok=False)
        self.assertEqual(self.files(), before)

    def test_refuse_linked_config(self):
        self.codex.parent.mkdir()
        source = self.home / "shared.toml"
        source.write_text("# shared\n")
        self.codex.symlink_to(source)
        before = self.files()
        self.install(ok=False)
        self.assertTrue(self.codex.is_symlink())
        self.assertEqual(self.files(), before)

    def test_uninstall_refuses_changed_files_or_registration(self):
        self.install()
        mcp = json.loads(self.mcp.read_text())
        mcp["mcpServers"]["cab-codex"]["command"] = "local-change"
        for path, value in ((self.runtime / "bridge.py", "# edited"), (self.mcp, json.dumps(mcp))):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_text(value)
                before = self.files()
                self.install("--uninstall", ok=False)
                self.install("--upgrade", ok=False)
                self.assertEqual(self.files(), before)
                path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
