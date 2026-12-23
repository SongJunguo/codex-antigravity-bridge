"""Offline tests. Never invoke an App, MCP provider, or model."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import agy_desktop as agy
import codex_desktop as codex
import desktop_tools as tools
import bridge


def integer(n):
    return bytes([n]) if n < 128 else bytes([(n & 127) | 128]) + integer(n >> 7)


def field(number, text):
    value = text.encode() if isinstance(text, str) else text
    return integer(8 * number + 2) + integer(len(value)) + value


class DesktopTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(root)
        self.state = self.root / "state"
        self.id = str(uuid.uuid4())
        self.enterContext(patch.object(agy, "APP", self.root))
        self.enterContext(patch.object(codex, "STATE", self.state))
        self.enterContext(patch.dict(os.environ, {"HOME": root}))
        self.args = {"cwd": root, "prompt": "hello", "requestId": "test_key"}

    def test_nested_bridge_disabled(self):
        req = {"id": 1, "method": "tools/list"}
        with patch.dict(os.environ, {"CAB_CHILD": "1"}):
            self.assertEqual(bridge.dispatch("codex", req)["result"]["tools"], [])
            call = dict(req, method="tools/call", params={"name": "codex-app"})
            self.assertIn("error", bridge.dispatch("codex", call))

    def test_native_links(self):
        for url in [
            "https://antigravity.google.com/u/1/remote/r/test/c/" + self.id + "?project=p",
            "https://antigravity.google.com/u/1/r/test?p=c%2F" + self.id + "%3Fproject%3Dp",
        ]:
            self.assertEqual(tools.thread_id("antigravity", url), self.id)
        self.assertEqual(tools.thread_id("codex", "codex://threads/" + self.id + "?hostId=test"), self.id)
        for bad in [self.id + "/../../", "codex://threads/" + self.id, "https://other.invalid/c/" + self.id]:
            with self.assertRaises(ValueError):
                tools.thread_id("antigravity", bad)

    def test_fresh_or_external_and_duplicate(self):
        response = dict(
            threadId=self.id,
            turnId="0",
            model=agy.AGY_MODEL,
            effort="xhigh",
            cwd=str(self.root),
            content="private words",
        )
        with patch.object(agy, "run", return_value=response) as run:
            args = dict(self.args, threadId=self.id)
            data = tools.call("antigravity", "antigravity-app-reply", args, self.state, lambda _: None)
            self.assertEqual(data["content"], "private words")
            self.assertEqual(run.call_args.args[2], self.id)
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                tools.call("antigravity", "antigravity-app-reply", args, self.state, lambda _: None)
            run.assert_called_once()
        log = next(self.state.rglob("*.json")).read_text()
        self.assertNotIn("private words", log)
        self.assertNotIn("hello", log)

    def test_no_app_call_without_explicit_target_or_path(self):
        with patch.object(codex, "run") as run:
            for args in [
                self.args,
                dict(self.args, threadId=self.id, cwd="."),
                dict(self.args, threadId=self.id, model="x"),
            ]:
                r = tools.handle("codex", "codex-app-reply", args, 1, self.state, lambda _: None)
                self.assertTrue(r["result"]["isError"])
            run.assert_not_called()

    def test_error_receipt(self):
        error = codex.DesktopError("timeout", "timeout")
        error.thread_id = self.id
        error.submitted = True
        with patch.object(codex, "run", side_effect=error) as run:
            r = tools.handle("codex", "codex-app", self.args, 4, self.state, lambda _: None)["result"]
            run.assert_called_once()
        self.assertTrue(r["isError"])
        self.assertEqual(r["structuredContent"]["requestId"], "test_key")
        self.assertEqual(r["structuredContent"]["status"], "uncertain")
        self.assertEqual(r["structuredContent"]["threadId"], self.id)

    def test_workspace_mismatch(self):
        db = sqlite3.connect(self.root / "conversation_summaries.db")
        self.addCleanup(db.close)
        db.execute("create table conversation_summaries(conversation_id TEXT,workspace_uris TEXT)")
        db.execute(
            "insert into conversation_summaries values(?,?)", (self.id, json.dumps([self.root.as_uri()]))
        )
        db.commit()
        agy._check_workspace(self.id, self.root)
        with self.assertRaises(agy.AppError):
            agy._check_workspace(self.id, self.root / "elsewhere")

    def test_invalid_project_and_busy_never_send(self):
        with self.assertRaises(agy.AppError):
            agy.describe({"id": self.id, "metadata": {"projectId": "other"}}, "paper", self.id)
        with patch.object(agy, "request", return_value={"state": "RUN_STATE_RUNNING"}) as query:
            with self.assertRaises(agy.AppError):
                agy.run("demo", self.root, self.id)
            self.assertEqual(query.call_count, 1)
            self.assertEqual(query.call_args.args[0]["op"], "get")

    def test_final_response_only(self):
        p = agy._db_path(self.id)
        p.parent.mkdir()
        db = sqlite3.connect(p)
        self.addCleanup(db.close)
        db.executescript(
            "CREATE TABLE steps(idx,step_type,status,step_payload,error_details);CREATE TABLE gen_metadata(idx,data);"
        )

        def add(idx, kind, payload, status=3, error=None):
            db.execute("INSERT INTO steps VALUES (?,?,?,?,?)", (idx, kind, status, payload, error))
            db.commit()

        before = agy._snapshot(self.id)
        user = field(19, field(2, "你好"))
        answer = "reply\n" + ("中文 abc" * 1000)
        reply = field(20, field(8, answer))
        db.execute("INSERT INTO gen_metadata VALUES (?,?)", (0, field(3, field(28, agy.AGY_MODEL))))
        add(0, 14, user)
        add(1, 15, reply)
        self.assertEqual(agy._snapshot(self.id, before, "你好"), ("0", answer))
        with self.assertRaises(agy.AppError):
            agy._snapshot(self.id, before, "wrong")
        add(2, 132, b"")
        self.assertIsNone(agy._snapshot(self.id, before, "你好"))
        add(3, 15, reply, 7, b"error")
        self.assertIsNone(agy._snapshot(self.id, before, "你好"))
        add(4, 15, reply, 3, b"error")
        self.assertIsNone(agy._snapshot(self.id, before, "你好"))
        db.execute("INSERT INTO gen_metadata VALUES (?,?)", (1, field(3, field(28, "flash"))))
        add(5, 15, reply)
        with self.assertRaisesRegex(agy.AppError, "Configured model"):
            agy._snapshot(self.id, before, "你好")
        add(6, 14, user)
        with self.assertRaisesRegex(agy.AppError, "overlapping"):
            agy._snapshot(self.id, before, "你好")


if __name__ == "__main__":
    unittest.main()
