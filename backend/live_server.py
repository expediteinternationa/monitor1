import asyncio
import json
import logging
import math
import os
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field

from docker_utils import docker_action, docker_logs, is_monitor_container, poll_docker
from file_store import file_store, parse_time
from gcp_inventory import GcpInventoryError, list_gcp_firewalls, list_gcp_instances
from site_checks import _public_addresses, check_public_url, parse_public_url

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


class AgentRegistration(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class AgentContainer(BaseModel):
    id: str = Field(min_length=12, max_length=64, pattern=r"^[a-fA-F0-9]+$")
    name: str = Field(max_length=255)
    image: str | None = Field(default=None, max_length=500)
    state: str | None = Field(default=None, max_length=40)
    status: str | None = Field(default=None, max_length=255)
    created: int | None = None
    cpu: float = Field(default=0, ge=0, le=10000)
    mem_used: int = Field(default=0, ge=0)
    mem_limit: int = Field(default=0, ge=0)
    net_rx: int = Field(default=0, ge=0)
    net_tx: int = Field(default=0, ge=0)
    ports: list[dict] = Field(default_factory=list, max_length=64)
    port_health: list[dict] = Field(default_factory=list, max_length=64)


class AgentReport(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    host: dict = Field(max_length=64)
    containers: list[AgentContainer] = Field(max_length=500)


class AgentCommandResult(BaseModel):
    ok: bool
    output: str = Field(default="", max_length=32_000)


class SiteCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2048)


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


async def website_check_loop():
    while True:
        sites = file_store.sites()
        semaphore = asyncio.Semaphore(20)

        async def check(site):
            async with semaphore:
                return site["id"], await check_public_url(site["url"])

        for site_id, result in await asyncio.gather(*(check(site) for site in sites)):
            file_store.record_site_check(site_id, result)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    file_store.prune()
    tasks = [
        asyncio.create_task(poll_loop()),
        asyncio.create_task(traffic_snapshot_loop()),
        asyncio.create_task(prune_loop()),
        asyncio.create_task(website_check_loop()),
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
    allow_origin_regex=r"https?://.*",
    allow_methods=["*"],
    allow_headers=["*"],
)


def source_online():
    updated_at = _snapshot["updated_at"]
    return bool(updated_at and (datetime.now(timezone.utc) - updated_at).total_seconds() < POLL_INTERVAL * 3)


def _agent_is_online(agent: dict) -> bool:
    last_seen = agent.get("last_seen")
    if not last_seen:
        return False
    try:
        return parse_time(last_seen) >= datetime.now(timezone.utc) - timedelta(seconds=45)
    except (TypeError, ValueError):
        return False


def _agent_sources() -> list[dict]:
    sources = []
    for agent in file_store.agents():
        host = dict(agent.get("host") or {})
        host["hostname"] = agent["name"]
        sources.append({
            "id": f"agent-{agent['id']}",
            "agent_id": agent["id"],
            "name": agent["name"],
            "kind": "agent",
            "online": _agent_is_online(agent),
            "host": host,
            "last_seen": agent.get("last_seen"),
            "read_only": False,
        })
    return sources


def _agent_containers() -> list[dict]:
    containers = []
    for agent in file_store.agents():
        source_id = f"agent-{agent['id']}"
        online = _agent_is_online(agent)
        for raw in agent.get("containers") or []:
            container = dict(raw)
            container.update({
                "key": f"{source_id}:{container['id']}",
                "source_id": source_id,
                "source_name": agent["name"],
                "source_online": online,
                "read_only": is_monitor_container(container),
                "mem_pct": round(container["mem_used"] / container["mem_limit"] * 100, 2)
                if container.get("mem_limit") else 0,
                "rx_rate": 0,
                "tx_rate": 0,
            })
            containers.append(container)
    return containers


def _all_containers() -> list[dict]:
    return [*_snapshot["containers"], *_agent_containers()]


def _find_container(key: str) -> dict | None:
    return next((row for row in _all_containers() if row["key"] == key), None)


async def _wait_for_agent_command(command_id: str, agent_id: str, timeout: float = 30) -> dict:
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        command = file_store.agent_command(command_id, agent_id)
        if not command:
            raise HTTPException(404, "Agent command no longer exists")
        if command["status"] == "complete":
            return command
        if command["status"] == "failed":
            raise HTTPException(502, command.get("output") or "Remote container action failed")
        await asyncio.sleep(0.25)
    raise HTTPException(504, "The production agent did not respond in time")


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
    containers = _all_containers()
    monitored_containers = [
        container for container in containers
        if not is_monitor_container(container)
    ]
    sources = [{"online": source_online()}, *_agent_sources()]
    active_hosts = []
    if source_online():
        active_hosts.append(_snapshot["host"])
    active_hosts.extend(agent["host"] for agent in file_store.agents() if _agent_is_online(agent))
    cpu_values = [float(host["cpu"]) for host in active_hosts if host.get("cpu") is not None]
    memory_values = [float(host["mem_pct"]) for host in active_hosts if host.get("mem_pct") is not None]
    return {
        "sources": len(sources),
        "sources_online": sum(bool(source["online"]) for source in sources),
        "containers": len(monitored_containers),
        "running": sum(container["state"] == "running" for container in monitored_containers),
        "stopped": sum(container["state"] != "running" for container in monitored_containers),
        "cpu": round(sum(cpu_values) / len(cpu_values), 1) if cpu_values else 0,
        "mem_pct": round(sum(memory_values) / len(memory_values), 1) if memory_values else 0,
    }


@app.get("/api/containers")
async def list_containers():
    return _all_containers()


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
        },
        *_agent_sources(),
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


@app.get("/api/gcp/firewalls")
async def gcp_firewalls():
    project_id = os.environ.get("GCP_PROJECT_ID") or None
    try:
        inventory = await list_gcp_firewalls(project_id)
    except GcpInventoryError as exc:
        logger.warning("GCP firewall inventory unavailable: %s", exc)
        return {
            "available": False,
            "project": project_id,
            "rules": [],
            "error": str(exc),
        }
    return {"available": True, **inventory, "error": None}


@app.get("/api/agents")
async def list_agents():
    return [
        {**agent, "online": _agent_is_online(agent)}
        for agent in file_store.agents()
    ]


@app.post("/api/agents")
async def register_agent(body: AgentRegistration):
    try:
        return file_store.create_agent(body.name.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/agents/{agent_id}")
async def revoke_agent(agent_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", agent_id):
        raise HTTPException(400, "Invalid agent ID")
    if not file_store.delete_agent(agent_id):
        raise HTTPException(404, "Agent not found")
    return {"ok": True}


def _require_agent(token: str | None) -> str:
    agent_id = file_store.authenticate_agent(token)
    if not agent_id:
        raise HTTPException(401, "Invalid or revoked agent token")
    return agent_id


@app.get("/api/agent/script.py", response_class=PlainTextResponse)
async def download_agent_script(request: Request, x_agent_token: str | None = Header(default=None)):
    agent_id = _require_agent(x_agent_token)
    if not file_store.agent(agent_id):
        raise HTTPException(401, "Agent has been revoked")
    script_path = Path(__file__).with_name("agent_script.py")
    try:
        script = script_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.error("Could not read agent script: %s", exc)
        raise HTTPException(500, "Agent script is unavailable") from exc
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    if scheme.lower() != "https":
        raise HTTPException(400, "Agent setup requires HTTPS")
    host = request.headers.get("host")
    if not host:
        raise HTTPException(400, "Dashboard host is unavailable")
    base_url = f"{scheme}://{host}".rstrip("/")
    return (
        script.replace("__API_URL__", base_url)
        .replace("__TOKEN__", x_agent_token)
    )


@app.post("/api/agent/report")
async def agent_report(body: AgentReport, x_agent_token: str | None = Header(default=None)):
    agent_id = _require_agent(x_agent_token)
    agent = file_store.agent(agent_id)
    if not agent:
        raise HTTPException(401, "Agent has been revoked")
    host_string_fields = {"os", "docker_version"}
    host_numeric_fields = {
        "cpus", "cpu", "mem_total", "mem_used", "mem_pct", "load1", "load5", "load15",
    }
    host = {}
    for key, value in body.host.items():
        if key in host_string_fields and isinstance(value, str):
            host[key] = value[:255]
        elif (
            key in host_numeric_fields
            and isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            host[key] = value
    host["hostname"] = agent["name"]
    containers = [container.model_dump() for container in body.containers]
    containers = [
        {**container, "read_only": is_monitor_container(container)}
        for container in containers
    ]
    try:
        file_store.report_agent(agent_id, host, containers)
    except KeyError as exc:
        raise HTTPException(401, "Agent has been revoked") from exc

    now = datetime.now(timezone.utc).isoformat()
    source_id = f"agent-{agent_id}"
    file_store.append_record(
        "host-metrics",
        {"ts": now, "key": source_id, "cpu": host.get("cpu", 0), "mem_pct": host.get("mem_pct", 0)},
    )
    return {"ok": True}


@app.get("/api/agent/commands")
async def agent_commands(x_agent_token: str | None = Header(default=None)):
    agent_id = _require_agent(x_agent_token)
    return [
        {key: command[key] for key in ("id", "container_id", "action", "tail")}
        for command in file_store.claim_agent_commands(agent_id)
    ]


@app.post("/api/agent/commands/{command_id}/result")
async def agent_command_result(
    command_id: str,
    body: AgentCommandResult,
    x_agent_token: str | None = Header(default=None),
):
    agent_id = _require_agent(x_agent_token)
    if not file_store.complete_agent_command(agent_id, command_id, body.ok, body.output):
        raise HTTPException(404, "Command not found")
    return {"ok": True}


@app.get("/api/sites")
async def list_sites():
    return file_store.sites()


@app.post("/api/sites")
async def add_site(body: SiteCreate):
    try:
        _, host, port = parse_public_url(body.url)
        await _public_addresses(host, port)
        return file_store.add_site(body.name.strip(), body.url.strip())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(400, f"Could not validate website address: {exc}") from exc


@app.delete("/api/sites/{site_id}")
async def remove_site(site_id: str):
    if not re.fullmatch(r"[a-f0-9]{32}", site_id):
        raise HTTPException(400, "Invalid website ID")
    if not file_store.delete_site(site_id):
        raise HTTPException(404, "Website not found")
    return {"ok": True}


@app.get("/api/hosts/history")
async def host_history(
    source_id: str = Query(SOURCE_ID),
    minutes: int = Query(60, ge=5, le=1440),
):
    if source_id == SOURCE_ID:
        return file_store.records_since("host-metrics", datetime.now(timezone.utc) - timedelta(minutes=minutes))[-1000:]
    if not source_id.startswith("agent-"):
        return []
    records = file_store.records_since("host-metrics", datetime.now(timezone.utc) - timedelta(minutes=minutes))
    return [row for row in records if row.get("key") == source_id][-1000:]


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
    container = _find_container(key)
    if not container:
        raise HTTPException(404, "Container not found")
    if container.get("source_id", "").startswith("agent-"):
        if container.get("read_only"):
            raise HTTPException(403, "Monitoring containers cannot be controlled")
        agent_id = container["source_id"][len("agent-"):]
        try:
            command = file_store.create_agent_command(agent_id, container["id"], "logs", tail)
        except TimeoutError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc
        result = await _wait_for_agent_command(command["id"], agent_id, timeout=10)
        return {"logs": result.get("output", "")}
    try:
        logs = await docker_logs(DOCKER_API_URL, container["id"], tail)
    except Exception as exc:
        raise HTTPException(502, f"Could not read container logs: {exc}") from exc
    return {"logs": logs}


@app.post("/api/containers/{key}/action")
async def container_action(key: str, body: ContainerActionRequest):
    container = _find_container(key)
    if not container:
        raise HTTPException(404, "Container not found")
    if container.get("read_only") or is_monitor_container(container):
        raise HTTPException(403, "The monitoring service containers cannot be controlled")
    if container.get("source_id", "").startswith("agent-"):
        agent_id = container["source_id"][len("agent-"):]
        try:
            command = file_store.create_agent_command(agent_id, container["id"], body.action)
        except TimeoutError as exc:
            raise HTTPException(503, str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(404, str(exc)) from exc
        await _wait_for_agent_command(command["id"], agent_id)
        return {"ok": True}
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
        "self_container": "Local Docker Engine",
        "mode": "file-backed",
        "agent_enabled": True,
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
