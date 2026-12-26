"""Synthetic stdio peer. No model requests, credentials or desktop changes."""

import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import codex_desktop as desktop

MODEL, EFFORT = "example-model", "medium"
ALTERNATE = "vendor/future-model:2"
ANSWER = "首行\n" + ("123汉" * 30000) + "完整末行"


def peer():
    def send(**fields):
        print(json.dumps(fields, ensure_ascii=False), flush=True)

    case, cwd, tid, turn = sys.argv[2:]
    thread = {"id": tid, "cwd": cwd, "status": {"type": "idle"}}
    reads = 0
    thread.update(model=MODEL, reasoningEffort=EFFORT)
    for raw in sys.stdin:
        req = json.loads(raw)
        method = req.get("method")
        with (Path(cwd) / "rpc.jsonl").open("a") as out:
            out.write(raw)
        if method == "initialize":
            value = {}
        elif method == "initialized" or not method:
            continue
        elif method == "model/list":
            if "cursor" not in req["params"]:
                value = {
                    "data": [
                        {"id": "hidden", "hidden": True},
                        {
                            "id": MODEL,
                            "model": MODEL,
                            "displayName": "Example",
                            "description": "SECRET_FAKE",
                            "supportedReasoningEfforts": [
                                {"reasoningEffort": v} for v in (EFFORT, "high")
                            ],
                            "defaultReasoningEffort": "high",
                        },
                    ],
                    "nextCursor": "second-page",
                }
            else:
                assert req["params"]["cursor"] == "second-page"
                value = {
                    "data": [{
                        "id": "not-the-slug",
                        "model": ALTERNATE,
                        "displayName": "Future",
                        "supportedReasoningEfforts": [{"reasoningEffort": "balanced"}, {"reasoningEffort": "fast"}],
                        "defaultReasoningEffort": "balanced",
                    }],
                    "nextCursor": "second-page" if case == "repeat-cursor" else None,
                }
        elif method == "thread/read":
            if case == "owner-model" and reads:
                thread["reasoningEffort"] = "high"
            if case in {"inherit", "owner-inherit"}:
                thread.update(model=ALTERNATE, reasoningEffort="fast")
            if case == "unknown-model":
                thread["model"] = None
            if case == "missing":
                send(id=req["id"], error={"code": -32600, "message": "SECRET_FAKE"})
                continue
            if case == "active":
                thread["status"]["type"] = "active"
            if case == "wrong-cwd":
                thread["cwd"] = str(Path(cwd).parent)
            if case == "archive":
                thread["path"] = "/mock/archived_sessions/file"
            value = {"thread": thread}
        elif method == "thread/turns/list":
            reads += 1
            status = "inProgress" if case == "pending" else "completed"
            changed = case == "concurrent" and reads == 2
            value = {"data": [{"id": "new" if changed else "existing", "status": status}]}
            if case == "owner-busy":
                value["data"][0].update(status="interrupted", completedAt=None)
            if case.startswith("owner") and reads >= 3:
                if case == "owner-many":
                    value["data"][0]["id"] = "unrelated"
                value["data"].insert(
                    0,
                    {
                        "id": turn,
                        "status": "completed",
                        "items": [
                            {
                                "type": "userMessage",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": "other" if case == "owner-other" else "测试\n" + ANSWER,
                                    }
                                ],
                            },
                            {"type": "agentMessage", "phase": "commentary", "text": "wait"},
                            {"type": "agentMessage", "phase": "final_answer", "text": ANSWER},
                        ],
                    },
                )
                if case == "owner-disappeared" and req["params"]["itemsView"] == "full":
                    value["data"] = []
                if case == "owner" and reads == 3:
                    value["data"][0].update(status="interrupted", completedAt=None)
            value["data"] = value["data"][:req["params"]["limit"]]
        elif method in {"thread/start", "thread/resume"}:
            if case.startswith("owner"):
                send(
                    id=req["id"],
                    error={"code": -32600, "message": f"thread {tid} already has an active writer"},
                )
                continue
            value = {
                "thread": thread,
                "cwd": cwd,
                "model": "unwanted" if case == "bad-model" else req["params"]["model"],
                "reasoningEffort": (
                    "high" if case == "effort" else req["params"]["config"]["model_reasoning_effort"]
                ),
            }
            if case == "wrong-id":
                thread["id"] = str(uuid4())
        elif method == "turn/start":
            tag = {"threadId": tid, "turnId": turn}
            send(
                method="item/completed",
                params={**tag, "item": {"type": "agentMessage", "phase": "commentary", "text": "waiting"}},
            )
            if case == "timeout":
                time.sleep(2)
                return
            send(id=req["id"], result={"turn": {"id": turn, "status": "inProgress"}})
            if case == "eof":
                return
            if case == "approval":
                send(id=87, method="item/fileChange/requestApproval", params=tag)
                decline = json.loads(sys.stdin.readline())
                assert decline == {"id": 87, "result": {"decision": "decline"}}
            if case == "reroute":
                send(method="model/rerouted", params=tag)
                return
            if case != "empty":
                item = {"type": "agentMessage", "phase": "final_answer", "text": ANSWER}
                send(method="item/completed", params={**tag, "item": item})
            for key in ("threadId", "turnId"):
                send(
                    method="item/completed",
                    params={
                        **tag,
                        key: str(uuid4()),
                        "item": {"type": "agentMessage", "phase": "final_answer", "text": "other"},
                    },
                )
            finished = {"id": turn, "status": "failed" if case == "failed" else "completed"}
            if case == "quota":
                finished["error"] = {"codexErrorInfo": "usageLimitExceeded", "message": "SECRET_FAKE"}
            send(method="turn/completed", params={"threadId": tid, "turn": finished})
            return
        else:
            raise AssertionError(method)
        send(id=req["id"], result=value)


class DesktopTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "paper space 测"
        self.root.mkdir()
        self.tid, self.turn = str(uuid4()), str(uuid4())
        self.enterContext(patch.multiple(desktop, CODEX_MODEL=MODEL, CODEX_EFFORT=EFFORT))
        self.enterContext(patch.object(desktop, "STATE", self.root.parent / "state"))
        self.trace = self.root / "rpc.jsonl"

    def run_case(self, case, *, new=False, timeout=4, **selection):
        command = [
            sys.executable,
            "-IB",
            str(Path(__file__).resolve()),
            "peer",
            case,
            str(self.root),
            self.tid,
            self.turn,
        ]
        env = {"HOME": str(self.root.parent)}
        with patch.object(desktop, "_launch", return_value=(command, env, "stub")):
            if case == "catalog":
                return desktop.models()
            return desktop.run(
                "测试\n" + ANSWER, self.root, None if new else self.tid, timeout=timeout, **selection
            )

    def sent(self):
        return [json.loads(x) for x in self.trace.read_text().splitlines()]

    def test_new_and_resume(self):
        for new in (True, False):
            result = self.run_case("approval", new=new)
            self.assertEqual(
                result,
                {
                    "threadId": self.tid,
                    "turnId": self.turn,
                    "content": ANSWER,
                    "model": MODEL,
                    "effort": EFFORT,
                    "transport": "stub",
                    "cwd": str(self.root),
                },
            )
            requests = {v["method"]: v.get("params") for v in self.sent()}
            self.assertEqual(
                requests["initialize"]["clientInfo"],
                {"name": "codex_antigravity_bridge", "version": desktop.VERSION},
            )
            self.assertEqual(new, "thread/start" in requests)
            self.assertEqual(not new, "thread/resume" in requests)
            options = requests["thread/start" if new else "thread/resume"]
            self.assertEqual(options["model"], MODEL)
            self.assertEqual(options["config"]["model_reasoning_effort"], EFFORT)
            self.assertEqual(requests["turn/start"]["model"], MODEL)
            self.assertEqual(requests["turn/start"]["effort"], EFFORT)
            if not new:
                self.assertEqual(requests["thread/resume"]["threadId"], self.tid)
            self.assertEqual(requests["turn/start"]["input"][0]["text"], "测试\n" + ANSWER)
            self.assertNotIn("approvalPolicy", requests["turn/start"])
            self.trace.unlink()

    def test_model_picker_pages_and_public_fields_only(self):
        catalog = self.run_case("catalog")
        self.assertEqual((catalog["defaultModel"], catalog["defaultEffort"]), (MODEL, EFFORT))
        self.assertEqual([row["id"] for row in catalog["models"]], [MODEL, ALTERNATE])
        self.assertEqual(catalog["models"][1], {
            "id": ALTERNATE, "name": "Future", "efforts": ["balanced", "fast"], "defaultEffort": "balanced"
        })
        self.assertNotIn("SECRET_FAKE", json.dumps(catalog))
        self.assertEqual([v["method"] for v in self.sent()], ["initialize", "initialized", "model/list", "model/list"])

    def test_model_and_effort_selection(self):
        for new, case, selection, expected in [
            (True, "new", {"model": ALTERNATE}, (ALTERNATE, "balanced")),
            (True, "new", {"effort": "high"}, (MODEL, "high")),
            (False, "inherit", {}, (ALTERNATE, "fast")),
            (False, "inherit", {"effort": "balanced"}, (ALTERNATE, "balanced")),
            (False, "inherit", {"model": MODEL}, (MODEL, "high")),
            (False, "switch", {"model": ALTERNATE, "effort": "fast"}, (ALTERNATE, "fast")),
        ]:
            with self.subTest(new=new, case=case, selection=selection):
                result = self.run_case(case, new=new, **selection)
                self.assertEqual((result["model"], result["effort"]), expected)
                calls = {r["method"]: r.get("params") for r in self.sent()}
                opts = calls["thread/start" if new else "thread/resume"]
                self.assertEqual((opts["model"], opts["config"]["model_reasoning_effort"]), expected)
                self.assertEqual((calls["turn/start"]["model"], calls["turn/start"]["effort"]), expected)
            self.trace.unlink()

    def test_missing_model_or_bad_effort_refused_before_submission(self):
        for case, selection in [
            ("unknown-model", {}),
            ("invalid", {"model": "hidden"}),
            ("invalid", {"model": ALTERNATE, "effort": EFFORT}),
            ("invalid", {"model": ALTERNATE, "effort": ""}),
            ("invalid", {"model": "vendor/kind\n"}),
            ("repeat-cursor", {"model": ALTERNATE}),
        ]:
            with self.subTest(case=case, selection=selection):
                with self.assertRaises(desktop.DesktopError) as err:
                    self.run_case(case, **selection)
                self.assertFalse(err.exception.submitted)
                methods = {r["method"] for r in self.sent()}
                self.assertFalse({"thread/resume", "thread/start", "turn/start"} & methods)
            self.trace.unlink()

    def test_owner_inheritance_and_switch_protection(self):
        with patch.object(desktop, "_queue_once") as queue:
            result = self.run_case("owner-inherit")
            queue.assert_called_once()
            self.assertEqual((result["model"], result["effort"]), (ALTERNATE, "fast"))
            with self.assertRaises(desktop.DesktopError) as err:
                self.run_case("owner-inherit", model=MODEL, effort=EFFORT)
            self.assertFalse(err.exception.submitted)
            queue.assert_called_once()

    def test_refuse_before_turn(self):
        for case, code in [
            ("active", "busy"),
            ("pending", "busy"),
            ("wrong-cwd", "cwd"),
            ("concurrent", "busy"),
            ("effort", "model"),
            ("bad-model", "model"),
            ("wrong-id", "id"),
            ("archive", "inactive"),
            ("missing", "rpc"),
        ]:
            with self.subTest(case=case):
                with self.assertRaises(desktop.DesktopError) as err:
                    self.run_case(case)
                self.assertEqual(err.exception.code, code)
                self.assertFalse(err.exception.submitted)
                self.assertNotIn("SECRET_FAKE", str(err.exception))
                methods = [v["method"] for v in self.sent()]
                self.assertNotIn("turn/start", methods)
                if case in {"pending", "active", "wrong-cwd", "archive"}:
                    self.assertNotIn("thread/resume", methods)
                self.trace.unlink()

    def test_no_automatic_resend(self):
        for case, code in [
            ("failed", "turn"),
            ("reroute", "model"),
            ("eof", "disconnected"),
            ("quota", "quota"),
            ("empty", "empty"),
            ("timeout", "timeout"),
        ]:
            with self.subTest(case=case):
                with self.assertRaises(desktop.DesktopError) as err:
                    self.run_case(case, timeout=0.5 if case == "timeout" else 4)
                self.assertTrue(err.exception.submitted)
                self.assertEqual(err.exception.thread_id, self.tid)
                self.assertEqual(err.exception.code, code)
                self.assertNotIn("SECRET_FAKE", str(err.exception))
                self.assertEqual(1, sum(v["method"] == "turn/start" for v in self.sent()))
                self.trace.unlink()

    def test_scope_and_local_lock(self):
        with patch.object(desktop, "_connect") as connect, desktop._lock(self.tid):
            for cwd, tid in [(self.root, "bad"), ("relative", self.tid), (self.root, self.tid)]:
                with self.assertRaises(desktop.DesktopError):
                    desktop.run("test", cwd, tid)
            connect.assert_not_called()

    def test_only_the_owning_window_receives_once(self):
        with patch.object(desktop, "_queue_once") as queue:
            result = self.run_case("owner")
            queue.assert_called_once()
            self.assertEqual(result["transport"], "desktop-owner-queue")
            self.assertEqual(result["turnId"], self.turn)
            self.assertEqual(result["content"], ANSWER)
            self.assertNotIn("turn/start", [r["method"] for r in self.sent()])

    def test_queue_and_server_use_same_binary(self):
        binary = str(self.root / "example-codex")
        with (
            patch.object(desktop, "CODEX_BIN", binary),
            patch.object(desktop.subprocess, "run") as send,
            patch.dict(os.environ, {"HOME": str(self.root)}, clear=True),
        ):
            send.return_value.returncode = 0
            self.assertEqual(desktop._launch()[0], [binary, "app-server"])
            rpc = Mock(deadline=time.monotonic() + 10)
            desktop._queue_once(rpc, self.root, self.tid, "hello")
            send.assert_called_once()
            self.assertEqual(
                send.call_args.args[0], [binary, "queue", "--thread", self.tid, "--message", "hello"]
            )
            self.assertEqual(send.call_args.kwargs["env"]["CAB_CHILD"], "1")

    def test_queue_refuses_mismatch(self):
        for case in ("owner-model", "owner-busy", "owner-other", "owner-many", "owner-disappeared"):
            with self.subTest(case=case), patch.object(desktop, "_queue_once") as queue:
                with self.assertRaises(desktop.DesktopError) as caught:
                    self.run_case(case)
                self.assertEqual(queue.call_count, int(case not in ("owner-model", "owner-busy")))
                self.assertEqual(caught.exception.submitted, case not in ("owner-model", "owner-busy"))
                self.assertNotIn("turn/start", [r["method"] for r in self.sent()])
                self.trace.unlink()

    def test_transport_and_identity(self):
        with patch.dict(
            os.environ,
            {"CODEX_HOME": str(self.root.parent), "CODEX_SESSION_ID": "parent", "AGY_EXEC_TIMEOUT_SEC": "1"},
            clear=True,
        ):
            cmd, env, route = desktop._launch()
            self.assertEqual(cmd, [desktop.CODEX_BIN, "app-server"])
            self.assertEqual(route, "app-server-stdio")
            self.assertEqual(env, {"CAB_CHILD": "1", "CODEX_HOME": str(self.root.parent)})
            path = self.root.parent / "app-server-control/app-server-control.sock"
            path.parent.mkdir()
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(str(path))
                self.assertEqual(desktop._launch()[2], "app-server-proxy")


if __name__ == "__main__":
    if sys.argv[1:2] == ["peer"]:
        peer()
    else:
        unittest.main()
