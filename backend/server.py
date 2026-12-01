import asyncio
import json
import logging
import os
import socket
import time
import uuid
from contextlib import suppress
from datetime import datetime, timezone, timedelta
from pathlib import Path

import psutil
from dotenv import load_dotenv
from fastapi import FastAPI, APIRouter, HTTPException, Header, Request, Query
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict
from pymongo import ASCENDING, DESCENDING, IndexModel
from starlette.middleware.cors import CORSMiddleware

from docker_utils import is_monitor_container, poll_docker, parse_ua, to_http
from database import client, db
import alerts
import controls

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

AGENT_TOKEN = os.environ['AGENT_TOKEN']
SELF_ID = "self"
SELF_CONTAINER = "monitor-dashboard"
MONITOR_SITE = "monitor-dashboard"
LIVE_SECONDS = 45
ONLINE_SECONDS = 60
logger = logging.getLogger(__name__)

DAY = 86400
INDEXES: dict[str, list[IndexModel]] = {
    "sources": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "containers": [
        IndexModel([("key", ASCENDING)], name="key", unique=True),
        IndexModel([("source_id", ASCENDING)], name="source_id"),
    ],
    "host_metrics": [
        IndexModel([("source_id", ASCENDING), ("ts", ASCENDING)], name="source_ts"),
        IndexModel([("ts", ASCENDING)], name="ttl", expireAfterSeconds=DAY),
    ],
    "container_metrics": [
        IndexModel([("key", ASCENDING), ("ts", ASCENDING)], name="key_ts"),
        IndexModel([("ts", ASCENDING)], name="ttl", expireAfterSeconds=DAY),
    ],
    "sessions": [
        IndexModel([("session_id", ASCENDING)], name="session_id", unique=True),
        IndexModel([("last_seen", DESCENDING)], name="last_seen"),
        IndexModel([("last_seen", ASCENDING)], name="ttl", expireAfterSeconds=7 * DAY),
    ],
    "pageviews": [
        IndexModel([("ts", ASCENDING)], name="ttl", expireAfterSeconds=7 * DAY),
        IndexModel([("site", ASCENDING), ("ts", ASCENDING)], name="site_ts"),
    ],
    "alerts": [IndexModel([("ts", DESCENDING)], name="ts_desc"),
               IndexModel([("ts", ASCENDING)], name="ttl", expireAfterSeconds=30 * DAY)],
    "alert_state": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "settings": [IndexModel([("id", ASCENDING)], name="id", unique=True)],
    "commands": [IndexModel([("source_id", ASCENDING), ("status", ASCENDING)], name="source_status"),
                 IndexModel([("id", ASCENDING)], name="id", unique=True),
                 IndexModel([("created_at", ASCENDING)], name="ttl", expireAfterSeconds=DAY)],
    "actions": [IndexModel([("key", ASCENDING), ("ts", DESCENDING)], name="key_ts"),
                IndexModel([("ts", ASCENDING)], name="ttl", expireAfterSeconds=30 * DAY)],
    "traffic_metrics": [
        IndexModel([("ts", ASCENDING)], name="ttl", expireAfterSeconds=DAY),
    ],
}


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await db[collection].create_indexes([model])
            except Exception as exc:
                logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(d):
    if isinstance(d, datetime):
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()
    return d


def clean(doc: dict) -> dict:
    doc.pop("_id", None)
    return {k: iso(v) for k, v in doc.items()}


app = FastAPI()
api = APIRouter(prefix="/api")


# ---------- ingestion ----------
async def ingest(source: dict, host: dict, containers: list[dict]) -> None:
    ts = now()
    sid = source["id"]
    await db.sources.update_one(
        {"id": sid},
        {"$set": {**source, "host": host, "last_seen": ts, "error": None}, "$setOnInsert": {"created_at": ts}},
        upsert=True,
    )
    await db.host_metrics.insert_one({"source_id": sid, "ts": ts, **{k: host.get(k) for k in
                                      ("cpu", "mem_pct", "mem_used", "load1", "load5", "load15")}})
    prev = {c["key"]: c async for c in db.containers.find({"source_id": sid}, {"_id": 0})}
    keys, metrics, docs = [], [], []
    for c in containers:
        key = f"{sid}:{c['id']}"
        keys.append(key)
        p = prev.get(key)
        rx_rate = tx_rate = 0.0
        if p and p.get("updated_at"):
            dt = (ts - p["updated_at"].replace(tzinfo=timezone.utc)).total_seconds()
            if dt > 0:
                rx_rate = max((c.get("net_rx", 0) - p.get("net_rx", 0)) / dt, 0)
                tx_rate = max((c.get("net_tx", 0) - p.get("net_tx", 0)) / dt, 0)
        mem_pct = round(c["mem_used"] / c["mem_limit"] * 100, 2) if c.get("mem_limit") else 0
        doc = {**c, "key": key, "source_id": sid, "source_name": source["name"], "mem_pct": mem_pct,
               "rx_rate": round(rx_rate, 1), "tx_rate": round(tx_rate, 1), "updated_at": ts}
        await db.containers.update_one({"key": key}, {"$set": doc}, upsert=True)
        docs.append(doc)
        metrics.append({"key": key, "ts": ts, "cpu": c.get("cpu", 0), "mem_pct": mem_pct, "mem_used": c.get("mem_used", 0),
                        "rx_rate": doc["rx_rate"], "tx_rate": doc["tx_rate"],
                        "connections": (c.get("traffic") or {}).get("connections")})
    if metrics:
        await db.container_metrics.insert_many(metrics)
    await db.containers.delete_many({"source_id": sid, "key": {"$nin": keys}})
    try:
        await alerts.evaluate(source, prev, docs)
    except Exception as e:
        logger.error("alert evaluation failed: %s", e)


class AgentContainer(BaseModel):
    model_config = ConfigDict(extra="allow")
    id: str
    name: str
    state: str | None = None
    cpu: float = 0.0
    mem_used: int = 0
    mem_limit: int = 0
    net_rx: int = 0
    net_tx: int = 0


class AgentReport(BaseModel):
    name: str
    host: dict
    containers: list[AgentContainer]


@api.post("/agent/report")
async def agent_report(body: AgentReport, x_agent_token: str = Header(None)):
    if x_agent_token != AGENT_TOKEN:
        raise HTTPException(401, "Invalid agent token")
    sid = "agent-" + body.name.lower().replace(" ", "-")
    await ingest({"id": sid, "name": body.name, "kind": "agent"}, body.host, [c.model_dump() for c in body.containers])
    return {"ok": True}


@api.get("/agent/script.py", response_class=PlainTextResponse)
async def agent_script(request: Request, token: str = Query(...), api_url: str | None = None):
    if token != AGENT_TOKEN:
        raise HTTPException(401, "Invalid agent token")
    base = (api_url or f"{request.headers.get('x-forwarded-proto', request.url.scheme)}://{request.headers.get('host')}").rstrip("/")
    src = (ROOT_DIR / "agent_script.py").read_text()
    return src.replace("__API_URL__", base).replace("__TOKEN__", token)


@api.get("/settings")
async def settings():
    return {"agent_token": AGENT_TOKEN, "self_container": SELF_CONTAINER}


# ---------- direct docker sources ----------
class DirectSource(BaseModel):
    name: str
    url: str


@api.post("/sources/test")
async def test_source(body: DirectSource):
    try:
        data = await poll_docker(body.url)
    except Exception as e:
        raise HTTPException(400, f"Could not reach Docker at {to_http(body.url)}: {e}")
    return {"ok": True, "containers": len(data["containers"]), "host": data["host"]}


@api.post("/sources/direct")
async def add_direct(body: DirectSource):
    sid = "direct-" + uuid.uuid4().hex[:8]
    await db.sources.insert_one({"id": sid, "name": body.name, "kind": "direct", "url": body.url,
                                 "created_at": now(), "last_seen": None, "host": {}})
    asyncio.create_task(poll_direct(await db.sources.find_one({"id": sid}, {"_id": 0})))
    return {"id": sid}


@api.delete("/sources/{sid}")
async def delete_source(sid: str):
    if sid == SELF_ID:
        raise HTTPException(400, "Cannot remove the dashboard itself")
    if not (await db.sources.delete_one({"id": sid})).deleted_count:
        raise HTTPException(404, "Source not found")
    await db.containers.delete_many({"source_id": sid})
    return {"ok": True}


@api.get("/sources")
async def list_sources():
    out = []
    async for s in db.sources.find({}, {"_id": 0}).sort("created_at", 1):
        ls = s.get("last_seen")
        s["online"] = bool(ls and (now() - ls.replace(tzinfo=timezone.utc)).total_seconds() < ONLINE_SECONDS)
        out.append(clean(s))
    return out


async def poll_direct(src: dict) -> None:
    try:
        data = await poll_docker(src["url"])
        await ingest({"id": src["id"], "name": src["name"], "kind": "direct", "url": src["url"]},
                     data["host"], data["containers"])
    except Exception as e:
        await db.sources.update_one({"id": src["id"]}, {"$set": {"error": str(e)[:300]}})


async def direct_loop():
    while True:
        try:
            srcs = await db.sources.find({"kind": "direct"}, {"_id": 0}).to_list(100)
            await asyncio.gather(*(poll_direct(s) for s in srcs))
        except Exception as e:
            logger.error("direct loop: %s", e)
        await asyncio.sleep(15)


# ---------- self monitoring ----------
async def self_loop():
    psutil.cpu_percent(None)
    proc = psutil.Process()
    boot = psutil.boot_time()
    while True:
        try:
            await asyncio.sleep(10)
            vm = psutil.virtual_memory()
            l1, l5, l15 = os.getloadavg()
            net = psutil.net_io_counters()
            host = {"hostname": socket.gethostname(), "cpus": psutil.cpu_count(), "cpu": psutil.cpu_percent(None),
                    "mem_total": vm.total, "mem_used": vm.total - vm.available, "mem_pct": vm.percent,
                    "load1": l1, "load5": l5, "load15": l15, "os": "Linux (dashboard host)"}
            container = {"id": "self", "name": SELF_CONTAINER, "image": "docker-monitor:latest (this dashboard)",
                         "state": "running", "status": f"Up {int((time.time() - boot) / 3600)} hours",
                         "ports": [{"private": 8001, "public": 443, "type": "tcp", "ip": "0.0.0.0"}],
                         "created": int(proc.create_time()), "cpu": host["cpu"], "mem_used": host["mem_used"],
                         "mem_limit": vm.total, "net_rx": net.bytes_recv, "net_tx": net.bytes_sent}
            await ingest({"id": SELF_ID, "name": "Dashboard (self)", "kind": "self"}, host, [container])
            await snapshot_traffic()
        except Exception as e:
            logger.error("self loop: %s", e)


async def snapshot_traffic():
    live = [session for session in await live_sessions({}) if session.get("site") != MONITOR_SITE]
    pages: dict = {}
    timestamp = now()
    for session in live:
        key = (session.get("site", ""), session.get("page", "/"))
        d = pages.setdefault(key, {"sessions": 0, "visitors": set(), "users": set()})
        d["sessions"] += 1
        visitor_id = session.get("visitor_id") or session.get("session_id")
        if visitor_id:
            d["visitors"].add(visitor_id)
        if session.get("user"):
            d["users"].add(session["user"])
    if pages:
        await db.traffic_metrics.insert_many([
            {
                "ts": timestamp,
                "site": site,
                "page": page,
                "active_sessions": data["sessions"],
                "live_visitors": len(data["visitors"]),
                "logged_in": len(data["users"]),
            }
            for (site, page), data in pages.items()
        ])


# ---------- tracking ----------
@api.get("/t.js")
async def tracker_js():
    return Response((ROOT_DIR / "tracker.js").read_text(), media_type="application/javascript",
                    headers={"Cache-Control": "public, max-age=300"})


@api.post("/track")
async def track(request: Request):
    try:
        e = json.loads(await request.body())
    except Exception:
        raise HTTPException(400, "Invalid payload")
    sid = str(e.get("session_id") or "")[:64]
    if not sid:
        raise HTTPException(400, "session_id required")
    ts = now()
    ua = request.headers.get("user-agent", "")
    s = lambda k, n=300: str(e.get(k) or "")[:n]  # noqa: E731
    page, etype = s("page", 500), s("type", 10)
    existing = await db.sessions.find_one({"session_id": sid}, {"_id": 0, "page": 1, "pages": 1})
    page_changed = not existing or existing.get("page") != page
    fields = {"site": s("site", 120), "container": s("container", 120), "visitor_id": s("visitor_id", 64),
              "page": page, "url": s("url", 800), "title": s("title"), "user_agent": ua[:400],
              **parse_ua(ua), "screen": s("screen", 20), "lang": s("lang", 20), "tz": s("tz", 60),
              "last_seen": ts, "left": etype == "leave"}
    if e.get("user"):
        fields["user"] = s("user", 120)
    if page_changed:
        fields["page_since"] = ts
    update = {
        "$set": fields,
        "$setOnInsert": {"first_seen": ts, "referrer": s("referrer", 500)},
        "$unset": {"ip": ""},
    }
    if etype == "view":
        update["$inc"] = {"pageviews": 1}
    await db.sessions.update_one({"session_id": sid}, update, upsert=True)
    if etype == "view":
        await db.pageviews.insert_one({"ts": ts, "site": fields["site"], "page": page, "session_id": sid,
                                       "visitor_id": fields["visitor_id"], "user": fields.get("user", "")})
    return {"ok": True}


async def live_sessions(extra: dict) -> list[dict]:
    since = now() - timedelta(seconds=LIVE_SECONDS)
    return await db.sessions.find({"last_seen": {"$gte": since}, "left": {"$ne": True}, **extra},
                                  {"_id": 0}).to_list(5000)


@api.get("/traffic/sessions")
async def traffic_sessions(site: str | None = None):
    query = {"site": site} if site else {}
    rows = [row for row in await live_sessions(query) if row.get("site") != MONITOR_SITE]
    rows.sort(key=lambda r: r["last_seen"], reverse=True)
    for row in rows:
        for field in ("ip", "city", "country", "cc", "region", "lat", "lon"):
            row.pop(field, None)
    return [clean(r) for r in rows]


@api.get("/traffic/pages")
async def traffic_pages():
    live = [session for session in await live_sessions({}) if session.get("site") != MONITOR_SITE]
    since = now() - timedelta(hours=24)
    pv = {}
    async for d in db.pageviews.aggregate([
        {"$match": {"ts": {"$gte": since}, "site": {"$ne": MONITOR_SITE}}},
        {"$group": {"_id": {"site": "$site", "page": "$page"}, "views": {"$sum": 1},
                    "visitors": {"$addToSet": "$visitor_id"}}},
    ]):
        pv[(d["_id"]["site"], d["_id"]["page"])] = {"views": d["views"], "visitors": len(d["visitors"])}
    pages: dict = {}
    for s in live:
        p = pages.setdefault((s["site"], s["page"]), {
            "active_sessions": 0, "visitors": set(), "users": set(),
            "container": s.get("container"), "title": s.get("title"),
        })
        p["active_sessions"] += 1
        visitor_id = s.get("visitor_id") or s.get("session_id")
        if visitor_id:
            p["visitors"].add(visitor_id)
        if s.get("user"):
            p["users"].add(s["user"])
    out = []
    for key in set(pv) | set(pages):
        p = pages.get(key, {})
        out.append({"site": key[0], "page": key[1], "title": p.get("title"), "container": p.get("container"),
                    "active_sessions": p.get("active_sessions", 0), "live": len(p.get("visitors", ())),
                    "logged_in": len(p.get("users", ())),
                    "users": sorted(p.get("users", ())), **pv.get(key, {"views": 0, "visitors": 0})})
    out.sort(key=lambda r: (-r["live"], -r["views"]))
    return out


@api.get("/traffic/history")
async def traffic_history(
    hours: int = Query(24, ge=1, le=168),
    site: str | None = None,
    page: str | None = None,
):
    since = now() - timedelta(hours=hours)
    match = {"$and": [{"ts": {"$gte": since}}, {"site": {"$ne": MONITOR_SITE}}]}
    if site:
        match["$and"].append({"site": site})
    if page:
        match["$and"].append({"page": page})
    rows = {}
    async for d in db.pageviews.aggregate([
        {"$match": match},
        {"$group": {"_id": {"$dateTrunc": {"date": "$ts", "unit": "hour"}}, "views": {"$sum": 1},
                    "visitors": {"$addToSet": "$visitor_id"}, "users": {"$addToSet": "$user"}}},
    ]):
        rows[d["_id"].replace(tzinfo=timezone.utc)] = d
    start = since.replace(minute=0, second=0, microsecond=0)
    out = []
    for i in range(hours + 1):
        h = start + timedelta(hours=i)
        d = rows.get(h, {})
        out.append({"ts": h.isoformat(), "views": d.get("views", 0), "visitors": len(d.get("visitors", [])),
                    "users": len([u for u in d.get("users", []) if u])})
    return out


@api.get("/traffic/live-history")
async def traffic_live_history(
    minutes: int = Query(60, ge=5, le=1440),
    site: str | None = None,
    page: str | None = None,
):
    since = now() - timedelta(minutes=minutes)
    match = {
        "ts": {"$gte": since},
        "site": {"$exists": True, "$ne": MONITOR_SITE},
        "page": {"$exists": True},
    }
    if site:
        match["site"] = site
    if page:
        match["page"] = page
    rows = await db.traffic_metrics.find(match, {"_id": 0}).sort("ts", 1).to_list(10000)
    step = max(len(rows) // 240, 1)
    return [clean(r) for r in rows[::step]]


# ---------- read APIs ----------
@api.get("/overview")
async def overview():
    sources = await list_sources()
    containers = await db.containers.find({}, {"_id": 0, "name": 1, "image": 1, "state": 1}).to_list(5000)
    containers = [container for container in containers if not is_monitor_container(container)]
    online = [s for s in sources if s["online"]]
    return {
        "sources": len(sources), "sources_online": len(online),
        "containers": len(containers), "running": sum(c.get("state") == "running" for c in containers),
        "stopped": sum(c.get("state") != "running" for c in containers),
        "cpu": round(sum((s.get("host") or {}).get("cpu") or 0 for s in online) / len(online), 1) if online else 0,
        "mem_pct": round(sum((s.get("host") or {}).get("mem_pct") or 0 for s in online) / len(online), 1) if online else 0,
    }


@api.get("/containers")
async def list_containers():
    rows = await db.containers.find({}, {"_id": 0}).sort([("source_id", 1), ("name", 1)]).to_list(5000)
    online = {s["id"]: s["online"] for s in await list_sources()}
    out = []
    for c in rows:
        c["source_online"] = online.get(c["source_id"], False)
        out.append(clean(c))
    return out


def downsample(rows: list, n: int = 240) -> list:
    step = max(len(rows) // n, 1)
    return [clean(r) for r in rows[::step]]


@api.get("/containers/{key}/history")
async def container_history(key: str, minutes: int = Query(60, ge=5, le=1440)):
    since = now() - timedelta(minutes=minutes)
    rows = await db.container_metrics.find({"key": key, "ts": {"$gte": since}}, {"_id": 0}).sort("ts", 1).to_list(20000)
    return downsample(rows)


@api.get("/hosts/history")
async def host_history(source_id: str, minutes: int = Query(60, ge=5, le=1440)):
    since = now() - timedelta(minutes=minutes)
    rows = await db.host_metrics.find({"source_id": source_id, "ts": {"$gte": since}}, {"_id": 0}).sort("ts", 1).to_list(20000)
    return downsample(rows)


app.include_router(api)
app.include_router(alerts.router)
app.include_router(controls.router)
app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
    allow_methods=["*"],
    allow_headers=["*"],
)
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')


@app.on_event("startup")
async def startup():
    app.state.tasks = [asyncio.create_task(ensure_indexes()), asyncio.create_task(self_loop()),
                       asyncio.create_task(direct_loop())]


@app.on_event("shutdown")
async def shutdown():
    for t in app.state.tasks:
        t.cancel()
        with suppress(asyncio.CancelledError):
            await t
    client.close()
