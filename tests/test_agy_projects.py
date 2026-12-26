"""Exercise the desktop sidecar without contacting an App or a model."""

import json
import os
import socketserver
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime"))
import agy_desktop as agy
import agy_projects
import host


class AntigravityProjectTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.repo = self.home / "模型 study"
        self.repo.mkdir()
        self.registry = self.home / ".gemini/config/projects"
        self.registry.mkdir(parents=True)
        app = self.home / ".gemini/antigravity"
        self.enterContext(patch.object(agy, "HOME", self.home))
        self.enterContext(patch.object(agy, "APP", app))
        self.enterContext(patch.dict(os.environ, ANTIGRAVITY_EXECUTABLE_DATA_DIR=str(app / "a/b/c")))

    def register(self, name, uri):
        obj = {"id": name, "projectResources": {"resources": [{"gitFolder": {"folderUri": uri}}]}}
        (self.registry / (name + ".json")).write_text(json.dumps(obj))

    def test_match_exact_local_folder_and_reject_ambiguity(self):
        uri = self.repo.as_uri()
        self.register("parent", self.home.as_uri())
        self.register("foreign", uri.replace("file:///", "file://remote/"))
        self.register("default-cli-project", uri)
        (self.registry / "broken.json").write_text("?")
        self.assertIsNone(agy_projects.resolve(self.home, self.repo))
        self.register("demo", uri + "/")
        self.assertEqual(agy_projects.resolve(self.home, self.repo), {"id": "demo"})
        self.register("another", uri)
        with self.assertRaises(agy_projects.ProjectError):
            agy_projects.resolve(self.home, self.repo)

    def test_configured_model_and_stale_requests(self):
        self.register("demo", self.repo.as_uri())
        tid = str(uuid4())
        info = {"id": tid, "metadata": {"projectId": "demo"},
                "state": {"runState": "RUN_STATE_IDLE", "updateTime": "now"}}
        rpc = self.enterContext(patch.object(agy, "rpc", return_value={"conversation": info}))
        send = self.enterContext(patch.object(agy.subprocess, "run"))
        send.return_value.returncode = 0
        self.enterContext(patch.object(agy, "AGY_MODEL", "example-model"))
        self.enterContext(patch.object(agy, "_catalog", return_value={
            "models": [{"id": "example-model", "defaultEffort": None, "efforts": []}]
        }))
        data = dict(op="create", cwd=str(self.repo), model="example-model")
        self.assertEqual(agy.dispatch(data)["threadId"], tid)
        self.assertEqual(rpc.call_args.args[1]["model"], "example-model")
        data.update(op="send", threadId=tid, prompt="sample", updated="now")
        for change in ({"updated": "before"}, {"model": "other"}):
            with self.assertRaises(agy.AppError):
                agy.dispatch(dict(data, **change))
        send.assert_not_called()
        self.assertTrue(agy.dispatch(data)["enqueued"])
        send.assert_called_once()
        self.assertIn("--model=example-model", send.call_args.args[0])

    def test_sidecar_health_and_sanitized_failure(self):
        sock = self.home / "test.sock"
        self.enterContext(patch.object(agy, "SOCK", sock))
        server = self.enterContext(socketserver.UnixStreamServer(str(sock), host.Handler))
        sock.chmod(0o600)
        server.timeout = 2

        def call(data):
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            try:
                return agy.request(data)
            finally:
                worker.join()

        self.assertEqual(call({"op": "health"})["version"], 2)
        with patch.object(host, "dispatch", side_effect=ValueError("private message")):
            with self.assertRaises(agy.AppError) as error:
                call({"op": "get"})
            self.assertNotIn("private message", str(error.exception))
