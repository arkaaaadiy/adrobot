from uuid import UUID

import httpx
from fastapi import HTTPException
from sqlalchemy import select

from .db import DemoCampaign, DemoStream


def brief(row):
    return {"id": int(row["id"]), "name": row.get("name") or row.get("domain") or str(row["id"])}


class LiveTracker:
    def __init__(self, client):
        self.client = client

    def call(self, method, path, **kwargs):
        try:
            response = self.client.request(method, path, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code == 404:
                raise HTTPException(404, "Объект не найден в Keitaro.") from exc
            raise HTTPException(502, f"Keitaro отклонил запрос {method} {path} (HTTP {code}).") from exc
        except (httpx.RequestError, ValueError) as exc:
            raise HTTPException(502, "Нет корректного ответа Keitaro. Проверьте подключение.") from exc

    def catalog(self, kind):
        path, params = {"domains": ("domains", {}), "groups": ("groups", {"type": "campaigns"}),
                        "sources": ("traffic_sources", {}), "offers": ("offers", {})}[kind]
        return [brief(r) for r in self.call("GET", path, params=params)
                if r.get("state") not in {"deleted", "disabled"}]

    def campaigns(self):
        result = []
        while True:
            page = self.call("GET", "campaigns", params={"offset": len(result), "limit": 250})
            if not page:
                break
            if result and page[0]["id"] == result[0]["id"]:
                break
            result.extend(page)
            if len(page) < 250:
                break
        return [r for r in result if r.get("state") != "deleted"]

    def offer(self, oid):
        row = self.call("GET", f"offers/{oid}")
        if row.get("state") in {"deleted", "disabled"}:
            raise HTTPException(422, "Этот оффер недоступен в Keitaro.")
        return brief(row)

    def streams(self, cid):
        return self.call("GET", f"campaigns/{cid}/streams")

    def stream(self, sid):
        return self.call("GET", f"streams/{sid}")

    def create_campaign(self, data):
        return self.call("POST", "campaigns", json=data)

    def create_stream(self, data):
        return self.call("POST", "streams", json=data)

    def activate(self, cid):
        return self.call("PUT", f"campaigns/{cid}", json={"state": "active"})

    def replace_offers(self, sid, offers):
        return self.call("PUT", f"streams/{sid}", json={"offers": offers})


CATALOG = {
    "domains": [(1, "demo.example")], "groups": [(1, "Тестовые кампании")],
    "sources": [(1, "Демоисточник")],
    "offers": [(101, "Atlas · Travel"), (102, "Orbit · Mobile"), (103, "Forma · Studio"),
               (104, "Nord · Outdoor"), (105, "Pulse · Fitness"), (106, "Lumen · Design")]
}


class DemoTracker:
    def __init__(self, db):
        self.db = db

    def catalog(self, kind):
        return [{"id": i, "name": n} for i, n in CATALOG[kind]]

    def offer(self, oid):
        for item in self.catalog("offers"):
            if item["id"] == oid:
                return item
        raise HTTPException(404, "Оффер с таким ID не найден.")

    def campaigns(self):
        return [dict(r.payload, id=r.id) for r in self.db.scalars(select(DemoCampaign))]

    def streams(self, cid):
        if not self.db.get(DemoCampaign, cid):
            raise HTTPException(404, "Кампания не найдена.")
        rows = self.db.scalars(select(DemoStream).where(DemoStream.campaign_id == cid))
        return [dict(r.payload, id=r.id) for r in rows]

    def stream(self, sid):
        row = self.db.get(DemoStream, sid)
        if not row:
            raise HTTPException(404, "Поток не найден.")
        return dict(row.payload, id=row.id)

    def create_campaign(self, data):
        row = DemoCampaign(payload=data)
        self.db.add(row)
        self.db.flush()
        return dict(data, id=row.id)

    def create_stream(self, data):
        row = DemoStream(payload=data, campaign_id=data["campaign_id"])
        self.db.add(row)
        self.db.flush()
        return dict(data, id=row.id)

    def activate(self, cid):
        row = self.db.get(DemoCampaign, cid)
        row.payload = dict(row.payload, state="active")

    def replace_offers(self, sid, offers):
        row = self.db.get(DemoStream, sid)
        row.payload = dict(row.payload, offers=offers)
        return dict(row.payload, id=sid)


def provisioning(tracker, data, token: UUID):
    """A stable alias lets a retry resume a partially created disabled campaign."""
    alias = f"ad{token.hex}"
    campaign = next((r for r in tracker.campaigns() if r.get("alias") == alias), None)
    fields = {k: data[k] for k in ("name", "domain_id", "group_id", "traffic_source_id")}
    if not campaign:
        campaign = tracker.create_campaign(dict(fields, alias=alias, type="position", state="disabled",
                                                notes=f'Adrobot {data["geo"]} / {data["offer_id"]}'))
    elif (any(str(campaign.get(k)) != str(v) for k, v in fields.items())
          or campaign.get("notes") != f'Adrobot {data["geo"]} / {data["offer_id"]}'):
        raise HTTPException(409, "Этот запрос уже использовался с другими параметрами.")
    cid = campaign["id"]
    if campaign.get("state") == "active":
        return cid
    # Keep this campaign disabled until both streams exist.
    flows = tracker.streams(cid)
    offers = [{"offer_id": data["offer_id"], "state": "active", "share": 100}]
    templates = [
        dict(name=f'{data["geo"]} → Google', type="forced", schema="redirect", action_type="http",
             action_payload="https://www.google.com/", position=1,
             filters=[{"name": "country", "mode": "accept", "payload": [data["geo"]]}]),
        dict(name="Офферы", type="default", schema="landings", action_type="http",
             position=2, offers=offers),
    ]
    for template in templates:
        if not any(f["name"] == template["name"] and f["type"] == template["type"] for f in flows):
            tracker.create_stream(dict(template, campaign_id=cid, state="active", collect_clicks=True))
    tracker.activate(cid)
    return cid


def seed_demo(tracker):
    if tracker.campaigns():
        return
    cid = provisioning(tracker, {"name": "Atlas / Австралия", "geo": "AU", "offer_id": 101,
                                 "domain_id": 1, "group_id": 1, "traffic_source_id": 1}, UUID(int=1))
    sid = tracker.streams(cid)[1]["id"]
    tracker.replace_offers(sid, [{"offer_id": oid, "share": share, "state": "active"}
                                 for oid, share in [(101, 34), (102, 33), (103, 33)]])
