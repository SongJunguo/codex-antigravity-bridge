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

    def test_read_only_app_catalog(self):
        catalog = {
            "models": [{"id": "next-1", "name": "New", "efforts": ["deep"], "defaultEffort": "deep"}],
            "defaultModel": "next-1", "defaultEffort": "deep", "source": "test",
        }
        for name, adapter in (("antigravity", agy), ("codex", codex)):
            tool = name + "-app-models"
            definitions = {t["name"]: t for t in tools.definitions(name)}
            self.assertTrue(definitions[tool]["annotations"]["readOnlyHint"])
            self.assertEqual(definitions[tool]["inputSchema"]["properties"], {})
            request = {"id": 2, "method": "tools/call", "params": {"name": tool}}
            with (
                self.subTest(name=name),
                patch.dict(os.environ, {"ARIS_DEBATE_CHILD": "0", "CAB_CHILD": "0"}),
                patch.object(bridge, "STATE", self.state),
                patch.object(adapter, "models", return_value=catalog, create=True) as models,
                patch.object(adapter, "run") as run,
            ):
                result = bridge.dispatch(name, request)["result"]
                self.assertFalse(result["isError"])
                self.assertEqual(result["structuredContent"], catalog)
                self.assertEqual(json.loads(result["content"][0]["text"]), catalog)
                for bad in ({"prompt": "invalid"}, {"cwd": str(self.root)}, [], None):
                    self.assertTrue(tools.handle(name, tool, bad, 3, self.state, self.fail)["result"]["isError"])
                models.assert_called_once_with()
                run.assert_not_called()
                self.assertFalse(list(self.state.rglob("*.json")))

    def test_catalog_unexpected_error_is_private(self):
        with patch.object(codex, "models", side_effect=ValueError("private config"), create=True):
            answer = tools.handle("codex", "codex-app-models", {}, 1, self.state, self.fail)
        self.assertTrue(answer["result"]["isError"])
        self.assertNotIn("private config", json.dumps(answer))

    def test_optional_model_and_effort_forwarding(self):
        for name, adapter in (("antigravity", agy), ("codex", codex)):
            for reply in (False, True):
                tool = name + ("-app-reply" if reply else "-app")
                spec = next(t["inputSchema"] for t in tools.definitions(name) if t["name"] == tool)
                for key in ("model", "effort"):
                    self.assertIn(key, spec["properties"])
                    self.assertNotIn("enum", spec["properties"][key])
                    self.assertNotIn(key, spec["required"])
                for options in ({}, {"model": "new-2"}, {"effort": "deep"},
                                {"model": "vendor/future-2.1", "effort": "deep"}):
                    args = dict(self.args, requestId=uuid.uuid4().hex, **options)
                    if reply:
                        args["threadId"] = self.id
                    turn = dict(threadId=self.id, turnId="1", cwd=str(self.root),
                                model="new-2", effort="deep", content="answer")
                    with self.subTest(tool=tool, options=options), patch.object(adapter, "run", return_value=turn) as run:
                        result = tools.handle(name, tool, args, 1, self.state, lambda _: None)["result"]
                        self.assertFalse(result["isError"])
                        run.assert_called_once_with("hello", self.root.resolve(), args.get("threadId"), timeout=900, **options)

    def test_invalid_selection_precedes_receipt_and_delivery(self):
        for name, adapter in (("antigravity", agy), ("codex", codex)):
            with patch.object(adapter, "run") as run:
                for key in ("model", "effort"):
                    for bad in (None, "", False, 1, {}, [], "--option", "bad\n", "a b", "x" * 193):
                        args = dict(self.args, **{key: bad})
                        result = tools.handle(name, name + "-app", args, 1, self.state, lambda _: None)
                        self.assertTrue(result["result"]["isError"])
                run.assert_not_called()
        self.assertFalse(list(self.state.rglob("*.json")))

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
                dict(self.args, threadId=self.id, model="--option"),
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
        with self.assertRaisesRegex(agy.AppError, "Requested model"):
            agy._snapshot(self.id, before, "你好")
        add(6, 14, user)
        with self.assertRaisesRegex(agy.AppError, "overlapping"):
            agy._snapshot(self.id, before, "你好")


if __name__ == "__main__":
    unittest.main()
