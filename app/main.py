from contextlib import asynccontextmanager, contextmanager
from typing import Literal
from uuid import UUID

from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import text

from . import config, editor
from .db import Flow, Session
from .tracker import DemoTracker, LiveTracker, brief, provisioning, seed_demo

STATIC = config.ROOT / "app" / "static"
COUNTRIES = (STATIC.parent / "countries.txt").read_text().split()


@contextmanager
def transaction(write=False):
    with Session.begin() as db:
        if write:
            db.execute(text("BEGIN IMMEDIATE"))
        yield db


@asynccontextmanager
async def lifespan(app):
    if config.MODE == "demo":
        with transaction(True) as db:
            seed_demo(DemoTracker(db))
        yield
        return
    with httpx.Client(base_url=config.TRACKER + "/admin_api/v1/",
                      headers={"Api-Key": config.KEY}, timeout=15) as client:
        app.state.client = client
        yield


app = FastAPI(title="Adrobot", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def tracker(db):
    return DemoTracker(db) if config.MODE == "demo" else LiveTracker(app.state.client)


@app.middleware("http")
async def localhost_only(request: Request, call_next):
    # Browser requests from another origin must never write with the server's API key.
    host = request.url.hostname
    if host not in {"localhost", "127.0.0.1", "::1", "testserver"}:
        return JSONResponse({"detail": "Используйте адрес localhost."}, status_code=403)
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if (origin and urlsplit(origin).netloc != request.headers.get("host")
                or request.headers.get("x-adrobot") != "1"):
            return JSONResponse({"detail": "Запрос из постороннего источника."}, status_code=403)
    return await call_next(request)


class NewCampaign(BaseModel):
    request_id: UUID
    name: str = Field(min_length=1, max_length=180)
    geo: str
    domain_id: int = Field(gt=0)
    group_id: int = Field(gt=0)
    traffic_source_id: int = Field(gt=0)
    offer_id: int = Field(gt=0)

    @field_validator("name", mode="before")
    @classmethod
    def clean_name(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("geo")
    @classmethod
    def country(cls, value):
        code = value.strip().upper()
        if code not in COUNTRIES:
            raise ValueError("Введите двухбуквенный код страны ISO 3166-1.")
        return code


class Change(BaseModel):
    action: Literal["add", "remove", "pin", "unpin", "weight", "cancel", "publish"]
    revision: int = Field(ge=0)
    offer_id: int | None = Field(default=None, gt=0)
    share: int | None = Field(default=None, ge=0, le=100)


@app.get("/")
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/api/setup")
def setup():
    with transaction() as db:
        api = tracker(db)
        return {"mode": config.MODE, "countries": COUNTRIES,
                **{k: api.catalog(k) for k in ("domains", "groups", "sources")}}


@app.get("/api/offers")
def offers(q: str = Query("", max_length=160)):
    with transaction() as db:
        api = tracker(db)
        term = q.strip().casefold()
        if term.isdecimal() and len(term) < 15:
            try:
                return [api.offer(int(term))]
            except HTTPException as exc:
                if exc.status_code in (404, 422):
                    return []
                raise
        return [r for r in api.catalog("offers") if term in r["name"].casefold()][:60]


@app.get("/api/campaigns")
def campaigns():
    with transaction() as db:
        return [brief(r) for r in reversed(tracker(db).campaigns())]


@app.post("/api/campaigns", status_code=201)
def create(data: NewCampaign):
    with transaction(True) as db:
        api = tracker(db)
        api.offer(data.offer_id)
        for kind, value in (("domains", data.domain_id), ("groups", data.group_id),
                            ("sources", data.traffic_source_id)):
            if value not in {i["id"] for i in api.catalog(kind)}:
                raise HTTPException(422, "Выбранный домен, группа или источник недоступны.")
        cid = provisioning(api, data.model_dump(exclude={"request_id"}), data.request_id)
        return {"id": cid, "name": data.name}


@app.get("/api/campaigns/{cid}/flows")
def flows(cid: int):
    with transaction() as db:
        return [editor.view(f) for f in editor.local_flows(db, cid)]


@app.post("/api/campaigns/{cid}/fetch")
def refresh(cid: int):
    with transaction(True) as db:
        return [editor.view(f) for f in editor.fetch(db, tracker(db), cid)]


@app.post("/api/flows/{sid}/change")
def change(sid: int, data: Change):
    with transaction(True) as db:
        flow = db.get(Flow, sid)
        if not flow:
            raise HTTPException(404, "Загрузите потоки кампании.")
        if flow.revision != data.revision:
            raise HTTPException(409, "Поток уже изменён. Откройте его актуальную версию.")
        if flow.schema != "landings":
            raise HTTPException(422, "Этот тип потока не содержит редактируемых офферов.")
        if data.action == "cancel":
            flow.working, flow.pins = flow.published, flow.saved_pins
        elif data.action == "publish":
            editor.publish(flow, tracker(db))
        elif data.offer_id is None:
            raise HTTPException(422, "Выберите оффер.")
        else:
            editor.edit(flow, tracker(db), data.action, data.offer_id, data.share)
        flow.revision += 1
        return editor.view(flow)
