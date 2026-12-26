"""The optional sender grants exactly one peer and no extra write tools."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import bridge
import opencode_peer as peer


class ReviewPolicyTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))

    def test_plan_is_scoped(self):
        real = self.home / "examples" / "demo"
        real.mkdir(parents=True)
        (real / "SKILL.md").write_text("# Demo")
        links = self.home / ".agents/skills"
        links.mkdir(parents=True)
        (links / "demo").symlink_to(real)
        rules = peer.read_policy()["agents"]["plan"]["permissions"]
        self.assertEqual(rules[0], dict(action="*", resource="*", effect="deny"))
        allowed = {r["action"] for r in rules if r["effect"] == "allow"}
        self.assertIn(str(real) + "/*", [r["resource"] for r in rules if r["action"] == "external_directory"])
        self.assertTrue({"read", "glob", "grep", "skill", "zotero-next_zotero_read_pdf_pages"} <= allowed)
        self.assertFalse({"shell", "edit", "subagent", "execute", "zotero-next_*",
                          "zotero-next_zotero_create_item", "cab-codex_codex-app"} & allowed)

    def test_one_peer_and_no_recursive_calls(self):
        for name in ("codex", "antigravity"):
            cfg = peer.desktop_request(name, Path(__file__).resolve())
            self.assertEqual(list(cfg["mcp"]["servers"]), ["cab-" + name])
            self.assertEqual([r["action"] for r in cfg["agents"]["plan"]["permissions"]
                              if r["action"].startswith("cab-")],
                             [f"cab-{name}_{name}-app", f"cab-{name}_{name}-app-reply", f"cab-{name}_{name}-app-models"])
        for marker in ("CAB_CHILD", "ARIS_DEBATE_CHILD"):
            with patch.dict(os.environ, {marker: "1"}):
                request = {"id": 1, "method": "tools/list"}
                self.assertEqual(bridge.dispatch("opencode", request)["result"]["tools"], [])
                request.update(method="tools/call", params={"name": "opencode"})
                self.assertIn("error", bridge.dispatch("opencode", request))

    def test_incompatible_peer(self):
        with self.assertRaises(peer.PeerError):
            peer.desktop_request("unknown", Path(__file__).resolve())
        with self.assertRaises(peer.PeerError):
            peer.desktop_request("codex", self.home / "missing")
