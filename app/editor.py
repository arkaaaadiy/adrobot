from fastapi import HTTPException
from sqlalchemy import select

from .db import Flow


def snapshot(stream):
    return {str(o["offer_id"]): {"share": int(o["share"]), "state": o.get("state", "active")}
            for o in stream.get("offers", []) if o.get("state") != "deleted"}


def dirty(flow):
    return flow.published != flow.working or flow.pins != flow.saved_pins


def distribute(working, pins):
    active = [key for key, row in working.items() if row["state"] == "active"]
    if not active:
        return working
    fixed = set(pins).intersection(active)
    free = sorted(set(active) - fixed, key=int)
    remaining = 100 - sum(working[k]["share"] for k in fixed)
    if remaining < 0 or (not free and remaining):
        raise HTTPException(422, "Снимите закрепление хотя бы с одной доли для пересчёта.")
    if free:
        base, extra = divmod(remaining, len(free))
        for index, key in enumerate(free):
            working[key] = dict(working[key], share=base + int(index < extra))
    return working


def view(flow):
    ids = dict.fromkeys([*flow.working, *flow.published, *flow.archive])
    rows = []
    for key in ids:
        row = flow.working.get(key)
        rows.append({"id": int(key), "name": flow.names.get(key, f"Оффер #{key}"),
                     "share": row["share"] if row else 0,
                     "state": row["state"] if row else "removed",
                     "pinned": key in flow.pins, "new": key not in flow.published
                     and key not in flow.archive and row is not None})
    return {"id": flow.id, "name": flow.name, "position": flow.position,
            "editable": flow.schema == "landings", "dirty": dirty(flow),
            "revision": flow.revision, "offers": rows}


def local_flows(db, cid):
    return list(db.scalars(select(Flow).where(Flow.campaign_id == cid)
                           .order_by(Flow.position, Flow.id)))


def fetch(db, tracker, cid):
    current = {f.id: f for f in local_flows(db, cid)}
    if any(dirty(f) for f in current.values()):
        raise HTTPException(409, "Перед загрузкой опубликуйте или отмените черновики.")
    streams = tracker.streams(cid)
    names = {str(r["id"]): r["name"] for r in tracker.catalog("offers")}
    result = []
    for remote in streams:
        sid = int(remote["id"])
        flow = current.pop(sid, None)
        if not flow:
            flow = Flow(id=sid, campaign_id=cid, revision=0, names={}, published={},
                        archive=[], pins=[], saved_pins=[])
            db.add(flow)
        actual = snapshot(remote)
        flow.name = remote.get("name") or f"Поток #{sid}"
        flow.position = remote.get("position") or 0
        flow.schema = remote.get("schema") or ("landings" if actual else "action")
        flow.names = {**flow.names, **{k: names[k] for k in actual if k in names}}
        flow.archive = sorted((set(flow.archive) | flow.published.keys()) - actual.keys(), key=int)
        flow.published = flow.working = actual
        flow.pins = flow.saved_pins = [k for k in flow.saved_pins
                                       if k in actual and actual[k]["state"] == "active"]
        flow.revision += 1
        result.append(flow)
    for stale in current.values():
        db.delete(stale)
    return sorted(result, key=lambda f: (f.position, f.id))


def edit(flow, tracker, action, oid, share=None):
    key = str(oid)
    working = dict(flow.working)
    pins = list(flow.pins)
    if action == "add":
        if key in working:
            raise HTTPException(409, "Этот оффер уже в потоке.")
        offer = tracker.offer(oid)
        flow.names = {**flow.names, key: offer["name"]}
        working[key] = {"state": "active", "share": 0}
    elif key not in working:
        raise HTTPException(404, "Оффер отсутствует в потоке.")
    elif action == "remove":
        del working[key]
        pins = [k for k in pins if k != key]
    elif action in {"pin", "weight"}:
        if working[key]["state"] != "active":
            raise HTTPException(422, "Закрепить можно только активный оффер.")
        if action == "weight":
            if share is None:
                raise HTTPException(422, "Укажите долю от 0 до 100.")
            working[key] = dict(working[key], share=share)
        pins = sorted(set(pins) | {key}, key=int)
    elif action == "unpin":
        pins = [k for k in pins if k != key]
    if action in {"add", "remove", "weight"}:
        working = distribute(working, pins)
    flow.working, flow.pins = working, pins


def publish(flow, tracker):
    current = tracker.stream(flow.id)
    if current.get("schema") != "landings" or int(current["campaign_id"]) != flow.campaign_id:
        raise HTTPException(409, "Настройки потока изменились. Отмените черновик и загрузите потоки.")
    actual = snapshot(current)
    if actual != flow.working:
        if actual != flow.published:
            raise HTTPException(409, "Офферы изменились в Keitaro. Отмените черновик и загрузите потоки заново.")
        offers = [{"offer_id": int(k), **v} for k, v in flow.working.items()]
        result = tracker.replace_offers(flow.id, offers)
        if snapshot(result) != flow.working:
            # Some versions return only partial stream data.
            if snapshot(tracker.stream(flow.id)) != flow.working:
                raise HTTPException(502, "Keitaro вернул другие доли. Проверьте поток перед повтором.")
    flow.archive = sorted((set(flow.archive) | flow.published.keys()) - flow.working.keys(), key=int)
    flow.published, flow.saved_pins = flow.working, flow.pins
