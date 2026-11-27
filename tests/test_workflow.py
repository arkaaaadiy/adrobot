"""Regression checks for the demo, local drafts and the Keitaro HTTP contract."""
import os
import tempfile
import unittest
from copy import deepcopy
from uuid import uuid4

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

# Never touch an existing demo or live tracker.
temporary = tempfile.TemporaryDirectory()
os.environ["ADROBOT_MODE"] = "demo"
os.environ["ADROBOT_DATA_DIR"] = temporary.name

from app import config
from app.db import DemoStream, Session
from app.main import app
from app.tracker import LiveTracker, provisioning

HEADERS = {"X-Adrobot": "1"}


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        command.upgrade(Config(str(config.ROOT / "alembic.ini")), "head")
        cls.client = TestClient(app, headers=HEADERS).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def setUp(self):
        self.form = dict(request_id=str(uuid4()), name="Тест", geo="au", domain_id=1, group_id=1,
                         traffic_source_id=1, offer_id=101)
        response = self.client.post("/api/campaigns", json=self.form)
        self.assertEqual(response.status_code, 201, response.text)
        self.cid = response.json()["id"]
        self.path = f"/api/campaigns/{self.cid}/fetch"
        self.flow = self.client.post(self.path, json={}).json()[1]

    def update(self, action, oid=None, **params):
        result = self.client.post(f'/api/flows/{self.flow["id"]}/change',
                                  json=dict(action=action, offer_id=oid,
                                            revision=self.flow["revision"], **params))
        self.assertEqual(200, result.status_code, result.text)
        self.flow = result.json()

    def shares(self):
        return {r["id"]: r["share"] for r in self.flow["offers"] if r["state"] == "active"}

    def test_creation_and_retry(self):
        self.assertEqual(self.client.post("/api/campaigns", json=self.form).json()["id"], self.cid)
        with Session() as db:
            from app.tracker import DemoTracker
            remote = DemoTracker(db)
            campaign = next(c for c in remote.campaigns() if c["id"] == self.cid)
            self.assertEqual(campaign["state"], "active")
            for field in ("domain_id", "group_id", "traffic_source_id"):
                self.assertEqual(campaign[field], self.form[field])
            first, second = remote.streams(self.cid)
            self.assertEqual(first["filters"][0]["payload"], ["AU"])
            self.assertEqual(first["action_payload"], "https://www.google.com/")
            self.assertEqual(second["offers"][0]["offer_id"], 101)
        self.assertEqual(self.client.post("/api/campaigns", json={**self.form, "geo": "ZZ"}).status_code, 422)

    def test_drafts_archive_and_pins(self):
        for oid in (102, 103, 104):
            self.update("add", oid)
        self.assertEqual(list(self.shares().values()), [25] * 4)
        self.assertEqual(self.client.post(self.path, json={}).status_code, 409)
        self.assertTrue(self.client.get(f"/api/campaigns/{self.cid}/flows").json()[1]["dirty"])
        self.update("cancel")
        self.assertEqual(len(self.flow["offers"]), 1)
        for oid in (102, 103, 104):
            self.update("add", oid)
        self.update("publish")
        self.update("pin", 101)
        self.update("remove", 104)
        self.assertEqual(self.shares(), {101: 25, 102: 38, 103: 37})
        self.update("publish")
        self.assertEqual(self.flow["offers"][-1]["state"], "removed")
        self.update("add", 104)
        self.assertEqual(list(self.shares().values()), [25] * 4)
        self.update("cancel")
        self.update("weight", 101, share=40)
        self.assertEqual(self.shares(), {101: 40, 102: 30, 103: 30})
        self.update("publish")

    def test_external_change_and_refresh(self):
        self.update("add", 102)
        self.update("publish")
        self.update("add", 103)
        with Session.begin() as db:
            s = db.get(DemoStream, self.flow["id"])
            s.payload = {**s.payload, "offers": [{"offer_id": 102, "share": 100, "state": "active"}]}
        endpoint = f'/api/flows/{self.flow["id"]}/change'
        req = dict(action="publish", revision=self.flow["revision"])
        self.assertEqual(self.client.post(endpoint, json=req).status_code, 409)
        self.update("cancel")
        self.flow = self.client.post(self.path, json={}).json()[1]
        removed = next(r for r in self.flow["offers"] if r["id"] == 101)
        self.assertEqual((removed["share"], removed["state"]), (0, "removed"))
        self.assertEqual(self.client.post(endpoint, json={**req, "action": "cancel"}).status_code, 409)
        self.update("add", 101)
        self.assertEqual(self.shares(), {102: 50, 101: 50})

    def test_zero_offers_and_overflow(self):
        self.update("remove", 101)
        self.update("publish")
        self.assertEqual(self.shares(), {})
        self.update("add", 101)
        self.assertEqual(self.shares(), {101: 100})
        self.update("add", 102)
        self.update("pin", 101)
        bad = self.client.post(f'/api/flows/{self.flow["id"]}/change',
                               json=dict(action="weight", offer_id=102, share=60,
                                         revision=self.flow["revision"]))
        self.assertEqual(bad.status_code, 422)
        self.update("unpin", 101)
        self.update("weight", 102, share=60)
        self.assertEqual(self.shares(), {101: 40, 102: 60})


class HttpContract(unittest.TestCase):
    def test_resume_after_stream_failure_and_partial_put(self):
        import json
        from fastapi import HTTPException
        from uuid import UUID

        campaigns, streams, changes = [], [], []
        fail_once = True

        def handle(req):
            nonlocal fail_once
            self.assertEqual(req.headers["Api-Key"], "fixture")
            path = req.url.path.removeprefix("/admin_api/v1/")
            data = json.loads(req.content) if req.content else {}
            if req.method == "GET" and path == "campaigns":
                out = campaigns
            elif req.method == "POST" and path == "campaigns":
                out = dict(data, id=18)
                campaigns.append(out)
            elif req.method == "GET" and path == "campaigns/18/streams":
                out = streams
            elif req.method == "POST" and path == "streams":
                if len(streams) == 1 and fail_once:
                    fail_once = False
                    return httpx.Response(500)
                out = dict(data, id=len(streams) + 1)
                streams.append(out)
            elif req.method == "PUT" and path == "campaigns/18":
                campaigns[0].update(data)
                out = campaigns[0]
            elif req.method == "PUT" and path == "streams/2":
                changes.append(data)
                streams[1].update(data)
                out = streams[1]
            else:
                self.fail(f"Unexpected request {req.method} {path}")
            return httpx.Response(200, json=deepcopy(out))

        with httpx.Client(base_url="https://tracker.example/admin_api/v1/", headers={"Api-Key": "fixture"},
                          transport=httpx.MockTransport(handle)) as client:
            tracker = LiveTracker(client)
            data = dict(name="Test", geo="AU", offer_id=101, domain_id=1, group_id=2, traffic_source_id=3)
            with self.assertRaises(HTTPException):
                provisioning(tracker, data, UUID(int=7))
            self.assertEqual(campaigns[0]["state"], "disabled")
            self.assertEqual(provisioning(tracker, data, UUID(int=7)), 18)
            self.assertEqual((len(campaigns), len(streams), campaigns[0]["state"]), (1, 2, "active"))
            tracker.replace_offers(2, [{"offer_id": 101, "share": 100, "state": "active"}])
            self.assertEqual(set(changes[0]), {"offers"})
