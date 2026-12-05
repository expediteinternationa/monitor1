import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from docker_utils import docker_action, docker_logs, is_monitor_container, poll_docker
from file_store import file_store, parse_time
from gcp_inventory import GcpInventoryError, list_gcp_instances

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)

DOCKER_API_URL = os.environ.get("DOCKER_API_URL", "http://docker-api:2375")
POLL_INTERVAL = 10
SOURCE_ID = "docker-host"
MONITOR_SITE = "monitor-dashboard"

_snapshot = {"host": {}, "containers": [], "updated_at": None, "error": None}


class ContainerActionRequest(BaseModel):
    action: Literal["start", "stop", "restart"]


_default_alert_settings = {
    "enabled": False,
    "recipients": [],
    "notify_stopped": True,
    "notify_cpu": True,
    "notify_recovery": True,
    "cpu_threshold": 80.0,
    "cpu_minutes": 5,
    "smtp_configured": False,
}
_alert_settings = file_store.load_alert_settings(_default_alert_settings)


def tracked_sessions(seconds: int):
    return [
        session
        for session in file_store.active_sessions(seconds)
        if session.get("site") != MONITOR_SITE
    ]


async def refresh_snapshot():
    global _snapshot
    try:
        result = await poll_docker(DOCKER_API_URL)
    except Exception as exc:
        logger.warning("Docker API poll failed: %s", exc)
        _snapshot = {**_snapshot, "error": str(exc)[:300]}
        return

    now = datetime.now(timezone.utc)
    previous = {container["id"]: container for container in _snapshot["containers"]}
    previous_time = _snapshot["updated_at"]
    elapsed = max((now - previous_time).total_seconds(), 0.001) if previous_time else 0
    containers = []
    for container in result["containers"]:
        old = previous.get(container["id"], {})
        container = {
            **container,
            "key": f"{SOURCE_ID}:{container['id']}",
            "source_id": SOURCE_ID,
            "source_name": result["host"].get("hostname") or "Local Docker Engine",
            "mem_pct": round(container["mem_used"] / container["mem_limit"] * 100, 2)
            if container["mem_limit"]
            else 0,
            "rx_rate": round(max(container["net_rx"] - old.get("net_rx", container["net_rx"]), 0) / elapsed, 1)
            if elapsed
            else 0,
            "tx_rate": round(max(container["net_tx"] - old.get("net_tx", container["net_tx"]), 0) / elapsed, 1)
            if elapsed
            else 0,
            "source_online": True,
            "read_only": is_monitor_container(container),
        }
        containers.append(container)
        file_store.append_record(
            "container-metrics",
            {
                "ts": now.isoformat(),
                "key": container["key"],
                "cpu": container["cpu"],
                "mem_pct": container["mem_pct"],
            },
        )

    file_store.append_record(
        "host-metrics",
        {"ts": now.isoformat(), "cpu": result["host"]["cpu"], "mem_pct": result["host"]["mem_pct"]},
    )
    _snapshot = {"host": result["host"], "containers": containers, "updated_at": now, "error": None}


async def poll_loop():
    while True:
        await refresh_snapshot()
        await asyncio.sleep(POLL_INTERVAL)


async def traffic_snapshot_loop():
    while True:
        grouped = {}
        for session in tracked_sessions(45):
            key = (session.get("site", ""), session.get("page", "/"))
            row = grouped.setdefault(key, {"visitors": set(), "users": set(), "sessions": 0})
            row["sessions"] += 1
            visitor_id = session.get("visitor_id") or session.get("session_id")
            if visitor_id:
                row["visitors"].add(visitor_id)
            if session.get("user"):
                row["users"].add(session["user"])
        timestamp = datetime.now(timezone.utc).isoformat()
        for (site, page), row in grouped.items():
            file_store.append_record(
                "traffic-metrics",
                {
                    "ts": timestamp,
                    "site": site,
                    "page": page,
                    "live": len(row["visitors"]),
                    "live_sessions": row["sessions"],
                    "users": len(row["users"]),
                },
            )
        await asyncio.sleep(15)


async def prune_loop():
    while True:
        await asyncio.sleep(3600)
        file_store.prune()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    file_store.prune()
    tasks = [
        asyncio.create_task(poll_loop()),
        asyncio.create_task(traffic_snapshot_loop()),
        asyncio.create_task(prune_loop()),
    ]
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(title="Expedite International live API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def source_online():
    updated_at = _snapshot["updated_at"]
    return bool(updated_at and (datetime.now(timezone.utc) - updated_at).total_seconds() < POLL_INTERVAL * 3)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "docker_online": source_online(),
        "updated_at": _snapshot["updated_at"].isoformat() if _snapshot["updated_at"] else None,
        "error": _snapshot["error"],
    }


@app.get("/api/overview")
async def overview():
    containers = _snapshot["containers"]
    monitored_containers = [
        container for container in containers
        if not is_monitor_container(container)
    ]
    online = source_online()
    return {
        "sources": 1,
        "sources_online": int(online),
        "containers": len(monitored_containers),
        "running": sum(container["state"] == "running" for container in monitored_containers),
        "stopped": sum(container["state"] != "running" for container in monitored_containers),
        "cpu": _snapshot["host"].get("cpu", 0),
        "mem_pct": _snapshot["host"].get("mem_pct", 0),
    }


@app.get("/api/containers")
async def list_containers():
    return _snapshot["containers"]


@app.get("/api/sources")
async def list_sources():
    host = _snapshot["host"]
    online = source_online()
    return [
        {
            "id": SOURCE_ID,
            "name": host.get("hostname") or "Local Docker Engine",
            "kind": "docker",
            "online": online,
            "host": host,
            "last_seen": _snapshot["updated_at"].isoformat() if _snapshot["updated_at"] else None,
            "error": _snapshot["error"],
            "read_only": True,
        }
    ]


@app.get("/api/gcp/instances")
async def gcp_instances():
    project_id = os.environ.get("GCP_PROJECT_ID") or None
    try:
        inventory = await list_gcp_instances(project_id)
    except GcpInventoryError as exc:
        logger.warning("GCP instance inventory unavailable: %s", exc)
        return {
            "available": False,
            "project": project_id,
            "instances": [],
            "error": str(exc),
        }
    return {"available": True, **inventory, "error": None}


@app.get("/api/hosts/history")
async def host_history(
    source_id: str = Query(SOURCE_ID),
    minutes: int = Query(60, ge=5, le=1440),
):
    if source_id != SOURCE_ID:
        return []
    return file_store.records_since("host-metrics", datetime.now(timezone.utc) - timedelta(minutes=minutes))


@app.get("/api/containers/{key}/history")
async def container_history(key: str, minutes: int = Query(60, ge=5, le=1440)):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return [
        row
        for row in file_store.records_since("container-metrics", cutoff)
        if row.get("key") == key
    ]


@app.get("/api/containers/{key}/logs")
async def container_logs(key: str, tail: int = Query(100, ge=1, le=1000)):
    container = next((row for row in _snapshot["containers"] if row["key"] == key), None)
    if not container:
        raise HTTPException(404, "Container not found")
    try:
        logs = await docker_logs(DOCKER_API_URL, container["id"], tail)
    except Exception as exc:
        raise HTTPException(502, f"Could not read container logs: {exc}") from exc
    return {"logs": logs}


@app.post("/api/containers/{key}/action")
async def container_action(key: str, body: ContainerActionRequest):
    container = next((row for row in _snapshot["containers"] if row["key"] == key), None)
    if not container:
        raise HTTPException(404, "Container not found")
    if is_monitor_container(container):
        raise HTTPException(403, "The monitoring service containers cannot be controlled")
    try:
        await docker_action(DOCKER_API_URL, container["id"], body.action)
    except Exception as exc:
        logger.warning("Container action %s failed for %s: %s", body.action, container["name"], exc)
        raise HTTPException(502, f"Could not {body.action} container: {exc}") from exc
    await refresh_snapshot()
    return {"ok": True}


@app.get("/api/traffic/sessions")
async def traffic_sessions(site: str | None = None):
    sessions = tracked_sessions(45)
    if site:
        sessions = [session for session in sessions if session.get("site") == site]
    return sorted(sessions, key=lambda session: session["last_seen"], reverse=True)


@app.get("/api/traffic/pages")
async def traffic_pages():
    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)
    page_data = {}
    for view in file_store.records_since("pageviews", now - timedelta(days=7)):
        if view.get("site") == MONITOR_SITE:
            continue
        key = (view.get("site", ""), view.get("page", "/"))
        row = page_data.setdefault(
            key,
            {
                "views": 0,
                "visitors": set(),
                "live_visitors": set(),
                "active_sessions": 0,
                "logged_in_users": set(),
            },
        )
        if parse_time(view["ts"]) >= since_24h:
            row["views"] += 1
            visitor_id = view.get("visitor_id") or view.get("session_id")
            if visitor_id:
                row["visitors"].add(visitor_id)
            if view.get("user"):
                row["logged_in_users"].add(view["user"])

    for session in tracked_sessions(45):
        key = (session.get("site", ""), session.get("page", "/"))
        row = page_data.setdefault(
            key,
            {
                "views": 0,
                "visitors": set(),
                "live_visitors": set(),
                "active_sessions": 0,
                "logged_in_users": set(),
            },
        )
        row["active_sessions"] += 1
        visitor_id = session.get("visitor_id") or session.get("session_id")
        if visitor_id:
            row["live_visitors"].add(visitor_id)
        if session.get("user"):
            row["logged_in_users"].add(session["user"])
        row.setdefault("container", session.get("container"))
        row.setdefault("title", session.get("title"))

    output = []
    for (site, page), row in page_data.items():
        output.append(
            {
                "site": site,
                "page": page,
                "title": row.get("title"),
                "container": row.get("container"),
                "live": len(row["live_visitors"]),
                "active_sessions": row.get("active_sessions", 0),
                "logged_in": len(row.get("logged_in_users", ())),
                "users": sorted(row["logged_in_users"]),
                "views": row["views"],
                "visitors": len(row["visitors"]),
            }
        )
    return sorted(output, key=lambda row: (-row["live"], -row["views"]))


@app.get("/api/traffic/history")
async def traffic_history(
    hours: int = Query(24, ge=1, le=168),
    site: str | None = None,
    page: str | None = None,
):
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    grouped = {}
    for view in file_store.records_since("pageviews", since):
        if (
            view.get("site") == MONITOR_SITE
            or (site and view.get("site") != site)
            or (page and view.get("page") != page)
        ):
            continue
        hour = datetime.fromisoformat(view["ts"]).replace(minute=0, second=0, microsecond=0)
        row = grouped.setdefault(hour, {"views": 0, "visitors": set(), "users": set()})
        row["views"] += 1
        visitor_id = view.get("visitor_id") or view.get("session_id")
        if visitor_id:
            row["visitors"].add(visitor_id)
        if view.get("user"):
            row["users"].add(view["user"])

    start = since.replace(minute=0, second=0, microsecond=0)
    return [
        {
            "ts": (start + timedelta(hours=index)).isoformat(),
            "views": grouped.get(start + timedelta(hours=index), {}).get("views", 0),
            "visitors": len(grouped.get(start + timedelta(hours=index), {}).get("visitors", ())),
            "users": len(grouped.get(start + timedelta(hours=index), {}).get("users", ())),
        }
        for index in range(hours + 1)
    ]


@app.get("/api/traffic/live-history")
async def traffic_live_history(
    minutes: int = Query(60, ge=5, le=1440),
    site: str | None = None,
    page: str | None = None,
):
    since = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    rows = [
        row
        for row in file_store.records_since("traffic-metrics", since)
        if row.get("site") != MONITOR_SITE
        and row.get("site")
        and row.get("page")
        and (not site or row.get("site") == site)
        and (not page or row.get("page") == page)
    ]
    step = max(len(rows) // 240, 1)
    return rows[::step]


@app.get("/api/alerts")
async def list_alerts():
    return []


class AlertSettings(BaseModel):
    enabled: bool = False
    recipients: list[str] = Field(default_factory=list)
    notify_stopped: bool = True
    notify_cpu: bool = True
    notify_recovery: bool = True
    cpu_threshold: float = Field(80, ge=1, le=1000)
    cpu_minutes: int = Field(5, ge=1, le=120)


@app.get("/api/alerts/settings")
async def get_alert_settings():
    return _alert_settings


@app.put("/api/alerts/settings")
async def update_alert_settings(settings: AlertSettings):
    _alert_settings.update(settings.model_dump())
    _alert_settings["smtp_configured"] = False
    file_store.save_alert_settings(_alert_settings)
    return _alert_settings


@app.post("/api/alerts/test")
async def test_alert():
    raise HTTPException(503, "Email alerts are unavailable in file-backed mode")


@app.get("/api/settings")
async def settings():
    return {
        "agent_token": "",
        "self_container": "Local Docker Engine",
        "mode": "file-backed",
    }


@app.get("/api/t.js", response_class=Response)
async def tracking_script():
    script = Path(__file__).with_name("tracker.js").read_text(encoding="utf-8")
    return Response(
        content=script,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=300"},
    )


@app.post("/api/track")
async def track(request: Request):
    try:
        payload = json.loads(await request.body())
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(400, "Invalid tracking payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(400, "Tracking payload must be an object")
    try:
        file_store.record_tracking(payload, request.headers.get("user-agent", ""))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@app.post("/api/sources/test")
@app.post("/api/sources/direct")
@app.delete("/api/sources/{source_id}")
async def unsupported_source_management():
    raise HTTPException(501, "Source management is disabled in file-backed read-only mode")


@app.get("/api/agent/script.py", response_class=PlainTextResponse)
async def unsupported_agent():
    raise HTTPException(501, "Agent integration is unavailable in file-backed mode")
