"""Synthetic desktop model catalogs, local receipts and sidecar calls only."""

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
import agy_desktop as app
import agy_models as picker


def available():
    return {
        "clientModelConfigs": [
            {"modelId": "example-beta-quick", "label": "Quick", "quotaInfo": {"note": "private"}},
            {"modelId": "example-beta-deep", "label": "Deep"},
            {"modelId": "standalone-next", "label": "Standalone"},
            {"modelId": "excluded", "isAvailable": False},
            {"modelId": "--untrusted"},
        ],
        "groupedModels": {
            "example-beta": {"supportedThinkingLevels": [
                {"thinkingSuffix": "quick"}, {"thinkingSuffix": "deep"}, {"thinkingSuffix": "hidden"}
            ]}
        },
        "session": "private",
    }


class ModelTests(unittest.TestCase):
    def setUp(self):
        self.options = picker.catalog(available(), "example-beta-quick")
        self.model = "example-beta-deep"
        self.tid = str(uuid.uuid4())
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(app, "APP", self.root))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.root),
            "ANTIGRAVITY_EXECUTABLE_DATA_DIR":str(self.root/"a/b/c")}))

    def test_public_fields_no_account_data_or_synthetic_models(self):
        with patch.object(app, "rpc", return_value=available()) as rpc:
            result = app.dispatch({"op": "models"})
        rpc.assert_called_once_with("GetCascadeModelConfigData", {})
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual([x["id"] for x in result["models"]],
                         ["example-beta-quick", self.model, "standalone-next"])
        self.assertEqual(self.options["defaultEffort"], "quick")
        self.assertEqual(picker.select(self.options), ("example-beta-quick", "quick"))
        self.assertEqual(picker.select(self.options, "standalone-next"), ("standalone-next", None))

    def test_exact_family_and_inheritance(self):
        for kw in ({"model": self.model}, {"model": "example-beta", "effort": "deep"},
                   {"effort": "deep"}, {"previous": self.model}):
            self.assertEqual(picker.select(self.options, **kw), (self.model, "deep"))
        for kw in ({"model":"missing"}, {"previous":"gone"}, {"model":self.model, "effort":"quick"},
                   {"model":"example-beta","effort":"hidden"}, {"effort":"bad"}):
            with self.assertRaises(app.AppError):
                picker.select(self.options, **kw)

    def test_catalog_absent_or_conflicting(self):
        data = available()
        data["clientModelConfigs"].append({"modelId": self.model, "label": "Other"})
        for raw in (data, {}, {"clientModelConfigs": []}):
            with self.assertRaises(app.AppError):
                picker.catalog(raw, self.model)

    def test_unknown_model_rejected_before_creation(self):
        with patch.object(app, "models", return_value=self.options), patch.object(app, "request") as request:
            with self.assertRaises(app.AppError) as failure:
                app.run("test", self.root, model="other")
            self.assertFalse(failure.exception.submitted)
            request.assert_not_called()

    def test_selected_id_reaches_create_send_and_receipt(self):
        calls = []
        def transport(payload):
            calls.append(payload)
            if payload["op"] == "create":
                return {"threadId": self.tid}
            if payload["op"] == "send":
                return {"enqueued": True}
            return {"state": "RUN_STATE_IDLE", "updated": str(len(calls))}
        with patch.object(app, "models", return_value=self.options), patch.object(app, "request", transport), \
             patch.object(app, "_check_workspace"), patch.object(app.time, "sleep"), \
             patch.object(app, "_snapshot", side_effect=[(-1,-1),("1","result")]) as receipt:
            result = app.run("test", self.root, model="example-beta", effort="deep")
        self.assertEqual([x["model"] for x in calls if x["op"] in ("create","send")], [self.model]*2)
        self.assertEqual(receipt.call_args.args[-1], self.model)
        self.assertEqual((result["model"], result["effort"]), (self.model, "deep"))

    def test_continue_inherits_exact_last_generation_without_using_the_default(self):
        db = app._db_path(self.tid)
        db.parent.mkdir()
        con = sqlite3.connect(db)
        self.addCleanup(con.close)
        con.executescript("create table steps(idx); create table gen_metadata(idx,data);")
        for i, name in enumerate(("example-beta-quick", self.model)):
            tag = bytes([226,1,len(name)]) + name.encode()
            con.execute("insert into gen_metadata values (?,?)", (i,bytes([26,len(tag)])+tag))
        con.commit()
        with patch.object(app, "models", return_value=self.options), patch.object(app, "_check_workspace"), \
             patch.object(app, "request", side_effect=[{"state":"RUN_STATE_IDLE","updated":"a"},{}]) as send:
            with self.assertRaisesRegex(app.AppError, "uncertain"):
                app.run("next", self.root, self.tid)
            self.assertEqual(send.call_args.args[0]["model"], self.model)
            self.assertEqual(send.call_count, 2)
        with self.assertRaises(app.AppError):
            app._previous_model(self.tid, 9)

    def test_sidecar_rechecks_exact_id(self):
        info = {"conversation": {"id": self.tid, "metadata": {"projectId": "demo"},
                                 "state":{"runState":"RUN_STATE_IDLE", "updateTime":"now"}}}
        with patch.object(app.agy_projects, "resolve", return_value={"id":"demo"}), \
             patch.object(app, "_catalog", return_value=self.options), \
             patch.object(app, "rpc", return_value=info) as rpc, patch.object(app.subprocess, "run") as send:
            send.return_value.returncode = 0
            request = {"cwd": str(self.root), "model": self.model, "op":"create"}
            app.dispatch(request)
            self.assertEqual(rpc.call_args.args[1]["model"], self.model)
            request.update(op="send", threadId=self.tid, updated="now", prompt="test")
            with self.assertRaises(app.AppError):
                app.dispatch(dict(request, model="gone"))
            send.assert_not_called()
            app.dispatch(request)
            self.assertIn("--model=" + self.model, send.call_args.args[0])
