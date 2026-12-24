"""Synthetic OpenCode CLI/API transcripts. No server, provider or user data required."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import codex_desktop
import desktop_tools
import opencode_peer as peer

SID = "ses_" + "a" * 26
OTHER = "ses_" + "b" * 26
LINK = "opencode://session/" + SID
MODEL = {"providerID": "example", "id": "reviewer", "variant": "max"}
PROMPT = "Check the example."
ANSWER = "Verified reply."
PRIVATE = "Unrelated intermediate output"


class OpenCodeTests(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = home / "sample project"
        self.root.mkdir()
        self.state = home / "state"
        self.enterContext(patch.object(codex_desktop, "STATE", self.state))
        env = {"HOME": str(home), "CAB_OPENCODE_BIN": str(home / "stub")}
        self.enterContext(patch.dict(os.environ, env, clear=True))
        self.process = self.enterContext(patch.object(peer.subprocess, "run", side_effect=self.respond))
        self.runs = []
        self.case = ""

    def respond(self, cmd, **options):
        def result(obj, code=0):
            return subprocess.CompletedProcess(cmd, code, json.dumps(obj).encode())

        if cmd[1] != "api":
            self.runs.append((cmd, options))
            if self.case == "timeout":
                raise subprocess.TimeoutExpired(cmd, 1, output=PRIVATE)
            events = [
                {"type": "tool_use", "part": {"output": PRIVATE}},
                {"type": "text", "part": {"text": PRIVATE}},
                {"type": "step_finish", "part": {"messageID": "last", "reason": "stop"}},
            ]
            sid = OTHER if self.case == "wrong-session" else SID
            raw = b"\n".join(json.dumps(dict(e, sessionID=sid)).encode() for e in events)
            return subprocess.CompletedProcess(cmd, 0, raw)

        url = urlsplit(cmd[-1])
        query = parse_qs(url.query)
        row = dict(id=SID, title=PRIVATE, model=MODEL, location={"directory": str(self.root)},
                   time={"idle": 2, "busy": 1, "updated": 2})
        match url.path.removeprefix("/api/"):
            case "model":
                data = [dict(MODEL, enabled=True, variants=[{"id": "max"}]),
                        dict(MODEL, id="disabled", enabled=False)]
            case "session":
                self.query = query
                data = [row, dict(row, id=OTHER, location={"directory": str(self.root.parent)}),
                        dict(row, id=OTHER, parentID=SID), dict(row, id=OTHER, time={"archived": 3})]
            case "session/active":
                data = {SID: {}} if self.case == "active" else {}
            case path if path == "session/" + SID:
                if self.case == "missing":
                    return result({"error": PRIVATE}, 1)
                if self.case == "directory":
                    row["location"]["directory"] += "/nested"
                if self.case in ("busy", "archived"):
                    row["time"][self.case] = 3
                if self.case == "child":
                    row["parentID"] = OTHER
                if self.case == "write-override":
                    row["permissions"] = [{"action": "edit", "resource": "*", "effect": "allow"}]
                if self.case == "changed-before" and self.prior_seen:
                    row["time"]["updated"] += 1
                if self.case in ("model-change", "wrong-effort") and self.runs:
                    row["model"] = dict(MODEL, variant="low")
                data = row
            case path if path in ("session/" + SID + "/permission", "session/" + SID + "/inbox"):
                data = [{"id": "pending"}] if path.endswith("/" + self.case) else []
            case path if path == "session/" + SID + "/message" and query.get("type") == ["user"]:
                self.prior_seen = True
                data = [{"id": "prior", "text": PRIVATE}]
                if self.runs:
                    data = data if "--session" in self.runs[-1][0] else []
                    if self.case == "overlap":
                        data = [{"id": "unexpected", "text": PRIVATE}]
                    data.insert(0, {"id": "current", "text": PROMPT})
            case path if path == "session/" + SID + "/message":
                model = dict(MODEL, variant="low") if self.case in ("rerouted", "wrong-effort") else MODEL
                data = [{"type": "idle", "outcome": "succeeded"},
                        {"id": "last", "type": "assistant", "agent": "plan", "time": {"completed": 3},
                         "model": model,
                         "finish": "stop", "content": [{"type": "reasoning", "text": PRIVATE},
                         {"type": "tool", "output": PRIVATE}, {"type": "text", "text": ANSWER}]}]
            case _:
                raise AssertionError("Unexpected OpenCode API route")
        return result({"data": data})

    def invoke(self, tool="opencode-reply", **options):
        args = {"cwd": str(self.root)}
        if tool in ("opencode", "opencode-reply"):
            args.update(prompt=PROMPT, requestId=self.case or "demo")
        if tool == "opencode-reply":
            args["threadId"] = LINK
        args.update(options)
        return desktop_tools.handle("opencode", tool, args, 1, self.state, lambda _: None)["result"]

    def test_exact_session_links(self):
        for value in (SID, LINK):
            self.assertEqual(peer.session_id(value), SID)
        for bad in (None, "ses_", LINK + "/extra", "https://example.invalid/" + SID, SID + "/../" + OTHER):
            with self.assertRaises(peer.PeerError):
                peer.session_id(bad)

    def test_discovery_filters_and_title_opt_in(self):
        self.assertEqual(self.invoke("opencode-list")["structuredContent"]["items"],
                         [{"threadId": SID, "busy": False, "updated": 2}])
        self.assertEqual(self.query["directory"], [str(self.root)])
        self.assertEqual(self.query["archived"], ["false"])
        self.assertIn(PRIVATE, str(self.invoke("opencode-list", includeTitles=True)))
        self.assertEqual(self.invoke("opencode-models")["structuredContent"]["items"],
                         [{"model": "example/reviewer", "variants": ["max"]}])
        self.assertEqual(len(self.runs), 0)

    def test_reject_before_delivery(self):
        with peer._lock(SID):
            self.assertTrue(self.invoke(requestId="locked")["isError"])
        self.process.assert_not_called()
        for self.case in ("missing", "directory", "busy", "active", "archived", "child",
                          "inbox", "permission", "write-override", "changed-before"):
            self.prior_seen = False
            with self.subTest(case=self.case):
                self.assertEqual(self.invoke()["structuredContent"]["status"], "not_sent")
                calls = self.process.call_count
                self.assertTrue(self.invoke()["isError"])
                self.assertEqual(self.process.call_count, calls)
        self.case = ""
        self.assertTrue(self.invoke(requestId="unknown", effort="unknown")["isError"])
        self.assertTrue(self.invoke(requestId="disabled", model="example/disabled")["isError"])
        self.assertEqual(len(self.runs), 0)

    def test_new_and_resume_return_only_verified_answer(self):
        for tool in ("opencode", "opencode-reply"):
            self.runs.clear()
            args = {"model": "example/reviewer", "effort": "max"} if tool == "opencode" else {}
            result = self.invoke(tool, requestId=tool, **args)
            self.assertFalse(result["isError"], result)
            self.assertEqual(result["structuredContent"]["content"], ANSWER)
            self.assertNotIn(PRIVATE, str(result))
            cmd, options = self.runs[-1]
            self.assertEqual(options["cwd"], self.root)
            self.assertEqual(options["input"], PROMPT.encode())
            self.assertNotIn(PROMPT, cmd)
            self.assertEqual("--session" in cmd, tool == "opencode-reply")
            if "--session" in cmd:
                self.assertEqual(cmd[cmd.index("--session") + 1], SID)
            self.assertEqual(cmd[cmd.index("--model") + 1], "example/reviewer#max")
            self.assertEqual(cmd[cmd.index("--agent") + 1], "plan")
            self.assertNotIn("--auto", cmd)
            self.assertIn("--standalone", cmd)
            config = json.loads(options["env"]["OPENCODE_CONFIG_CONTENT"])
            rules = config["agents"]["plan"]["permissions"]
            self.assertEqual(rules[0], {"action": "*", "resource": "*", "effect": "deny"})
            allowed = {r["action"] for r in rules if r["effect"] == "allow"}
            self.assertTrue({"read", "glob", "grep", "skill", "zotero-next_zotero_read_pdf_pages"} <= allowed)
            self.assertFalse({"shell", "edit", "subagent", "*"} & allowed)
            self.assertTrue(self.invoke(tool, requestId=tool, **args)["isError"])
            self.assertEqual(len(self.runs), 1)

    def test_uncertain_never_resends_or_leaks(self):
        for self.case in ("timeout", "wrong-session", "overlap", "rerouted", "model-change", "wrong-effort"):
            self.runs.clear()
            with self.subTest(case=self.case):
                result = self.invoke()
                self.assertEqual(result["structuredContent"]["status"], "uncertain")
                self.assertNotIn(PRIVATE, str(result))
                self.assertTrue(self.invoke()["isError"])
                self.assertEqual(len(self.runs), 1)

    def tearDown(self):
        for path in (self.state / "receipts").glob("*.json"):
            receipt = path.read_text()
            for value in (PROMPT, ANSWER, PRIVATE, str(self.root)):
                self.assertNotIn(value, receipt)


if __name__ == "__main__":
    unittest.main()
