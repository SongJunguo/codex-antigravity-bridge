"""Exercise the optional installer with disposable clients and no model access."""

import json
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVER = "cab-opencode"


class OpenCodeInstallTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="test home ")))
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
        self.codex = self.home / ".codex/config.toml"
        self.mcp = self.home / ".gemini/config/mcp_config.json"
        self.runtime = self.home / ".local/share/codex-antigravity-bridge-opencode/runtime"

    def install(self, *flags, base=False, ok=True):
        script = "install.py" if base else "install_opencode.py"
        result = subprocess.run(
            [sys.executable, "-IB", script, *flags], env=self.env, cwd=ROOT,
            text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr + result.stdout)

    def files(self):
        return {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

    def test_standalone_registration_and_tools(self):
        self.install("--doctor", ok=False)
        self.install("--upgrade", ok=False)
        self.assertFalse(self.files())
        self.install()
        self.install("--doctor")
        self.assertFalse(self.mcp.with_name("config.json").exists())
        self.assertFalse((self.home / ".config/opencode").exists())
        entries = (
            tomllib.loads(self.codex.read_text())["mcp_servers"][SERVER],
            json.loads(self.mcp.read_bytes())["mcpServers"][SERVER],
        )
        self.assertEqual(entries[0]["tool_timeout_sec"], 1860)
        self.assertEqual(entries[1]["timeoutSeconds"], 1860)
        for entry in entries:
            self.assertEqual(entry["command"], sys.executable)
            self.assertEqual(entry["args"], ["-IB", str(self.runtime / "bridge.py"), "opencode"])
        messages = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "offline-test", "version": "1"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
        ]
        proc = subprocess.run(
            [entries[0]["command"], *entries[0]["args"]], cwd=self.home, env=self.env,
            input="".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages),
            text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        hello, listing = map(json.loads, proc.stdout.splitlines())
        self.assertIn("tools", hello["result"]["capabilities"])
        names = [t["name"] for t in listing["result"]["tools"]]
        self.assertCountEqual(names, ["opencode-list", "opencode-models", "opencode", "opencode-reply"])

    def test_coexistence_reinstall_and_removal(self):
        self.install(base=True)
        settings = self.home / ".config/opencode/opencode.jsonc"
        settings.parent.mkdir(parents=True)
        settings.write_text('// unmanaged\n{"mcp":{}}\n')
        before = self.files()
        self.install()
        installed = self.files()
        self.install()
        self.install("--upgrade")
        self.assertEqual(self.files(), installed)
        self.install("--doctor", base=True)
        self.install("--uninstall")
        self.assertEqual(self.files(), before)

    def test_preflight_preserves_existing_entries(self):
        self.mcp.parent.mkdir(parents=True)
        self.mcp.write_text('{"mcpServers":{"cab-opencode":{"command":"other"}}}')
        before = self.files()
        self.install(ok=False)
        self.assertEqual(self.files(), before)
        self.mcp.unlink()
        self.codex.parent.mkdir()
        self.codex.write_text('[mcp_servers.cab-opencode]\ncommand = "other"\n')
        before = self.files()
        self.install(ok=False)
        self.assertEqual(self.files(), before)

    def test_uninstall_protects_modified_files_entries_and_symlinks(self):
        self.install()
        for path, data in (
            (self.runtime / "opencode_peer.py", b"# custom"),
            (self.mcp, b'{"mcpServers":{}}'),
            (self.codex, self.codex.read_bytes() + b'enabled = false\n'),
        ):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(data)
                before = self.files()
                self.install("--doctor", ok=False)
                self.install("--uninstall", ok=False)
                self.install("--upgrade", ok=False)
                self.assertEqual(self.files(), before)
                path.write_bytes(original)
        shared = self.home / "shared.toml"
        self.codex.rename(shared)
        self.codex.symlink_to(shared)
        before = self.files()
        self.install("--uninstall", ok=False)
        self.install("--upgrade", ok=False)
        self.assertEqual(self.files(), before)
        self.assertTrue(self.codex.is_symlink())


if __name__ == "__main__":
    unittest.main()
